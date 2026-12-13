"""Optional project HAL inputs. Each reader owns its socket or serial device."""

import importlib.util
import json
import sys
from contextlib import contextmanager
from math import isfinite
from pathlib import Path
from threading import Event, Thread
from time import monotonic

APP_DIR = Path(__file__).resolve().parent
HAL_ROOT = (APP_DIR if getattr(sys, "frozen", False) else APP_DIR.parent) / "Seres-RoboDog-main"


def hal_module(name):
    spec = importlib.util.spec_from_file_location(name, HAL_ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def enabled_channels():
    with (HAL_ROOT / "signals_config.json").open(encoding="utf-8-sig") as file:
        devices = json.load(file)["devices"]
    return tuple(signal for device in devices if device["id"] == "ut3200"
                 for signal in device["signals"] if signal["enabled"] is True)


def temperatures(reply):
    if not reply:
        return ()
    readings = []
    for field in reply.strip().strip("<>").split(","):
        try:
            value = float(field.strip().strip("<>"))
        except ValueError:
            value = float("nan")
        readings.append(value if isfinite(value) and -200 <= value <= 1800 else None)
    return tuple(readings)


@contextmanager
def serial_session(port):
    try:
        hal = hal_module("ut3200_serial")
    except ModuleNotFoundError as exc:
        if exc.name != "serial":
            raise
    else:
        config = {key: hal.CONFIG[key] for key in ("baudrate", "bytesize", "parity", "stopbits", "timeout")}
        with hal.serial.Serial(port=port, write_timeout=1, **config) as serial:
            yield lambda command: hal.HAL_UT3200_Query(serial, command)
        return

    # The bundled Conda Qt5 environment already provides QtSerialPort.
    from qtpy.QtCore import QIODevice
    from qtpy.QtSerialPort import QSerialPort

    serial = QSerialPort(port)
    serial.setBaudRate(9600)
    serial.setDataBits(QSerialPort.Data8)
    serial.setParity(QSerialPort.NoParity)
    serial.setStopBits(QSerialPort.OneStop)
    serial.setFlowControl(QSerialPort.NoFlowControl)
    if not serial.open(QIODevice.ReadWrite):
        raise OSError(serial.errorString())
    try:
        yield lambda command: qt_serial_query(serial, command)
    finally:
        serial.close()


def qt_serial_query(serial, command):
    serial.clear(serial.Input)
    packet = (command + "\n").encode("ascii")
    if serial.write(packet) != len(packet) or (serial.bytesToWrite() and not serial.waitForBytesWritten(1000)):
        raise OSError(serial.errorString())
    if not command.endswith("?"):
        return None
    deadline = monotonic() + 2
    data = bytearray()
    while (remaining := deadline - monotonic()) > 0:
        if serial.bytesAvailable() or serial.waitForReadyRead(max(1, int(remaining * 1000))):
            data.extend(bytes(serial.readAll()))
            payload = bytes(data).lstrip(b"\r\n")
            if b"\r" in payload or b"\n" in payload:
                break
            if len(data) > 4096:
                raise ValueError("串口响应超过预期长度")
        elif serial.error() not in (serial.TimeoutError, serial.NoError):
            raise OSError(serial.errorString())
        else:
            break
    reply = data.decode("ascii", errors="replace").strip().splitlines()
    return reply[0] if reply else None


class InputReader:
    def __init__(self, kind, *args):
        self.kind = kind
        self.port = args[1] if kind == "UDP" else None
        self.stop = Event()
        self.sample = None
        self.status = "正在打开…"
        self.channels = ()
        self.thread = Thread(target=self._read, args=args, daemon=True)
        self.thread.start()

    def _read(self, *args):
        try:
            if self.kind == "UT3200":
                self._serial(*args)
            else:
                self._udp(*args)
        except (OSError, ValueError, KeyError, ImportError) as exc:
            self.status = str(exc)
        finally:
            self.stop.set()

    def _serial(self, port, configure):
        self.channels = enabled_channels()
        with serial_session(port) as query:
            identification = query("*IDN?")
            if not identification or "UT320" not in identification.upper():
                raise ValueError("串口未识别出 UT3200 系列仪器")
            if configure:
                for command in ("MEAS:MODEL tc-k", "MEAS:RATE fast", "MEAS:START on"):
                    if self.stop.is_set():
                        return
                    query(command)
            self.status = identification[:100]
            while not self.stop.is_set():
                result = temperatures(query("FETCH?"))
                if result:
                    self.sample = (monotonic(), result)
                self.stop.wait(0.5)

    def _udp(self, address, port):
        hal = hal_module("udp_receive")
        with hal.HAL_Dog_Open(address, port, timeout=0.3) as stream:
            self.status = f"监听 {address}:{port}"
            while not self.stop.is_set():
                try:
                    data, source = stream.recvfrom(65535)
                    if len(data) > 4096:
                        continue
                    fields = data.decode("utf-8").split(",")
                except (TimeoutError, UnicodeError):
                    continue
                if fields and not fields[-1].strip():
                    fields.pop()
                if fields:
                    self.sample = (monotonic(), (f"{source[0]}:{source[1]}", tuple(
                        field.strip()[:120] for field in fields[:48])))
