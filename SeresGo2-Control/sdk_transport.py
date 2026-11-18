"""SDK2 bridge transport. The desktop never publishes low-level commands."""

import re
import subprocess
import sys
from dataclasses import dataclass, replace
from math import degrees, hypot, isfinite
from pathlib import PurePosixPath
from queue import Empty, PriorityQueue, SimpleQueue
from threading import Event, Lock, Thread
from time import monotonic

from motion_control import MotorFeedback, RobotState

SDK_JOINTS = tuple(f"{leg}_{axis}_joint" for leg in ("FR", "FL", "RR", "RL")
                   for axis in ("hip", "thigh", "calf"))
SDK_MODES = {0: "idle", 1: "stand", 2: "pose", 3: "walk", 5: "lie", 6: "lock",
             7: "damp", 8: "recovery", 10: "sit"}
MAX_GO2_SPEED = 0.5
STREAM_TIMEOUT = 0.65
TOKEN = re.compile(r"[A-Za-z0-9_@.:-]+\Z")


@dataclass(frozen=True)
class LiveStatus:
    mode: int
    gait: int
    height: float
    velocity: tuple
    yaw_rate: float
    gyroscope: tuple
    acceleration: tuple
    foot_force: tuple
    battery: tuple  # state of charge (%), bus voltage (V), bus current (A)


def bridge_command(host, path, interface, control):
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,15}", interface):
        raise ValueError("填写 Linux 中实际接入 Go2 的网卡名，例如 enp3s0")
    if not PurePosixPath(path).is_absolute() or not re.fullmatch(r"/[A-Za-z0-9_./-]+", path):
        raise ValueError("桥接程序需填写 Linux 绝对路径，路径中不能有空格")
    args = [path, interface, *(["--control"] if control else [])]
    if not host and sys.platform.startswith("linux"):
        return args
    if not host or host.startswith("-") or not TOKEN.fullmatch(host):
        raise ValueError("填写 Linux 网关的 SSH 地址，例如 operator@192.168.123.100")
    return ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=2", "-o", "ServerAliveCountMax=2",
            "--", host, *args]


def numeric(fields, count):
    if len(fields) != count:
        raise ValueError("桥接帧字段数错误")
    result = tuple(float(field) for field in fields)
    if not all(map(isfinite, result)):
        raise ValueError("桥接帧包含无效数值")
    return result


class SDKTransport:
    label = "Go2 真机 · SDK2"

    def __init__(self, argv, control=False):
        self.control = control
        self.enabled = False
        self.argv = argv
        self._closed = Event()
        self._hello = False
        self._queue = PriorityQueue(maxsize=24)
        self._events = SimpleQueue()
        self._lock = Lock()
        self._serial = 0
        self._sequence = 0
        self._state = None
        self._motors = ()
        self._battery = (None,) * 3
        self._pending = None
        self._ack = 0
        self._confirmed = None
        self._stationary = 0
        self._next_ping = 0.0
        self._frame_error = False
        Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            with subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
                Thread(target=self._write, args=(process,), daemon=True).start()
                for line in process.stdout:
                    try:
                        self._frame(line.decode("utf-8", errors="replace"), monotonic())
                    except ValueError as exc:
                        if not self._frame_error:
                            self._events.put(("异常", str(exc)))
                            self._frame_error = True
                if not self._closed.is_set():
                    self._events.put(("通信", f"SDK2 桥接已断开（退出码 {process.wait()}）"))
        except OSError as exc:
            self._events.put(("异常", f"SDK2 桥接启动失败：{exc}"))
        finally:
            self._closed.set()

    def _write(self, process):
        try:
            while not self._closed.is_set():
                try:
                    _, _, line = self._queue.get(timeout=0.1)
                except Empty:
                    continue
                process.stdin.write((line + "\n").encode("ascii"))
                process.stdin.flush()
        except OSError:
            pass
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass

    @property
    def closed(self):
        return self._closed.is_set()

    @property
    def handshake(self):
        return self._hello

    def low_snapshot(self, now):
        with self._lock:
            if not self.closed and self._motors and now - self._motors[0].received_at < STREAM_TIMEOUT:
                return self._battery, self._motors
        return (None, None, None), ()

    def close(self):
        self.enabled = False
        self._closed.set()

    def events(self):
        while not self._events.empty():
            yield self._events.get_nowait()

    def validate_step(self, step):
        if step.mode == "stand" or (step.mode == "walk" and step.gait == "straight"
                                     and step.speed <= MAX_GO2_SPEED):
            return
        raise ValueError("真机工况支持站立和直行（0.01–0.50 m/s）")

    def _enqueue(self, line, priority):
        if self._closed.is_set() or self._queue.full():
            raise OSError("桥接链路不可用")
        self._serial += 1
        self._queue.put_nowait((priority, self._serial, line))

    def poll(self, now):
        if self._closed.is_set():
            self.enabled = False
            return None
        if now >= self._next_ping:
            self._next_ping = now + 0.15
            # Drop heartbeats while a write is blocked, so old ones cannot extend the lease.
            if self._queue.empty():
                self._enqueue("PING", 2)
        with self._lock:
            if self._state is not None and now - self._state.received_at < STREAM_TIMEOUT:
                if self._state.received_at > now:
                    # A reader frame may arrive between the GUI clock sample and this lock.
                    self._state = replace(self._state, received_at=now)
                return self._state
            return None

    def healthy(self, now):
        with self._lock:
            return (not self._closed.is_set() and self._hello and self._state is not None
                    and now - self._state.received_at <= STREAM_TIMEOUT and not self._state.fault
                    and bool(self._motors) and now - self._motors[0].received_at <= STREAM_TIMEOUT)

    def send(self, command_id, step, now):
        self.validate_step(step)
        if not self.enabled or not self.healthy(now):
            raise OSError("真机控制未授权，或高层/低层反馈不完整")
        with self._lock:
            self._set_pending(command_id, step)
        line = f"MOVE {command_id} {step.speed:.6f}" if step.mode == "walk" else f"STAND {command_id}"
        self._enqueue(line, 1)

    def stop(self, command_id, now):
        if not self.control or not self._hello:
            raise OSError("当前桥接会话只读")
        with self._lock:
            self._set_pending(command_id, None)
        # Clear any motion frame the writer has not yet dequeued.
        while True:
            try:
                self._queue.get_nowait()
            except Empty:
                break
        self._enqueue(f"STOP {command_id}", 0)

    def _set_pending(self, command_id, step):
        self._pending = (command_id, step)
        self._ack = self._stationary = 0
        self._confirmed = None

    def _frame(self, line, now):
        if not line.startswith("S2 "):
            if line.strip() and not self._hello:
                self._events.put(("桥接", line.strip()[:240]))
            return
        fields = line.split()
        if len(fields) < 2:
            raise ValueError("桥接帧缺少类型")
        kind, payload = fields[1], fields[2:]
        with self._lock:
            if kind == "HELLO":
                mode = "control" if self.control else "readonly"
                self._hello = payload == ["1", mode]
                if not self._hello:
                    raise ValueError("SDK2 桥接版本或权限不匹配")
                self._events.put(("通信", "SDK2 握手成功，等待 DDS 状态"))
            elif self._hello and kind == "L":
                battery, motors = self._parse_low(payload, now)
                self._battery, self._motors = battery, motors
            elif self._hello and kind == "S":
                self._sport(payload, now)
            elif self._hello and kind == "ACK" and len(payload) == 2:
                command_id, code = map(int, payload)
                if self._pending and command_id == self._pending[0]:
                    self._ack = command_id if code == 0 else 0
                    self._events.put(("指令" if code == 0 else "异常",
                                      f"SDK2 指令 #{command_id} 返回 {code}"))

    @staticmethod
    def _parse_low(payload, now):
        soc, voltage, current, *values = numeric(payload, 63)
        battery = (soc if 0 <= soc <= 100 else None, voltage, current)
        motors = []
        for index, joint in enumerate(SDK_JOINTS):
            temperature, torque, angle, rate, lost = values[5 * index:5 * index + 5]
            motors.append(MotorFeedback(joint, now, temperature, torque, None,
                                        "SDK2 低层反馈 · 温度测点未标注 · tau_est",
                                        angle, rate, int(lost)))
        return battery, tuple(motors)

    def _sport(self, payload, now):
        mode, gait, error, height, yaw, *data = numeric(payload, 24)
        position, velocity, attitude = data[:3], data[3:6], data[6:9]
        speed = hypot(*velocity[:2])
        stopped = speed <= 0.04 and abs(yaw) <= 0.08 and gait == 0
        active_mode = SDK_MODES.get(mode, "unknown")
        fresh_low = self._motors and now - self._motors[0].received_at <= STREAM_TIMEOUT
        fault = f"Go2 运动错误码 {int(error)}" if error else ""
        if self._pending and self._ack == self._pending[0]:
            command, step = self._pending
            if step is None:
                matches = stopped
            elif step.mode == "stand":
                matches = stopped and mode in (0, 1, 6) and height >= 0.22
            else:
                matches = (not fault and mode == 3 and not stopped
                           and abs(speed - step.speed) <= max(0.01, 0.15 * step.speed))
            self._stationary = self._stationary + 1 if matches else 0
            if self._stationary >= 3:
                self._confirmed = command
                self._pending = None
        if stopped and mode in (0, 1, 6) and height >= 0.22:
            active_mode = "stand"
        if not fresh_low and self.enabled:
            fault = fault or "Go2 低层反馈超时"
        self._sequence += 1
        self._state = RobotState(
            self._sequence, now, active_mode, "已停止" if stopped else "运动反馈", speed,
            tuple(position), tuple(map(degrees, attitude)), stopped, self._confirmed, fault,
            motors=self._motors if fresh_low else (),
            telemetry=LiveStatus(int(mode), int(gait), height, tuple(velocity), yaw, tuple(data[9:12]),
                                 tuple(data[12:15]), tuple(map(int, data[15:])),
                                 self._battery if fresh_low else (None,) * 3),
        )
