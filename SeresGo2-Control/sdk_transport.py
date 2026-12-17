"""SDK2 bridge transport. The desktop never publishes low-level commands."""

import re
import subprocess
import sys
from dataclasses import dataclass, replace
from math import cos, degrees, hypot, isfinite, sin
from pathlib import PurePosixPath
from queue import Empty, PriorityQueue, SimpleQueue
from threading import Event, Lock, Thread
from time import monotonic

from motion_control import CONFIRMED_GO2_MODES, GO2_ACTIONS, MotorFeedback, RobotState

SDK_JOINTS = tuple(f"{leg}_{axis}_joint" for leg in ("FR", "FL", "RR", "RL")
                   for axis in ("hip", "thigh", "calf"))
SDK_MODES = {0: "idle", 2: "pose", 3: "walk", 6: "lock",
             **{code: mode for mode, code in CONFIRMED_GO2_MODES.items()}}
MAX_GO2_SPEED = 0.5
ACROBATIC_MODES = frozenset(("front_flip", "back_flip", "left_flip", "front_pounce", "handstand"))
SHUTDOWN_ID = 1 << 31
DAMP_MODE = 7
MOVEMENT = {
    "straight": (1, 0, 0), "reverse": (-1, 0, 0), "left": (0, 1, 0), "right": (0, -1, 0),
    "yaw_left": (0, 0, 1), "yaw_right": (0, 0, -1), "turn": (1, 0, 1),
    "fast": (1, 0, 0), "trot": (1, 0, 0), "static_walk": (1, 0, 0), "economic": (1, 0, 0),
}
VERBS = {
    "crouch": "StandDown", "sit": "Sit", "balance": "BalanceStand", "recover": "RecoveryStand",
    **{mode: api for mode, (_, api) in GO2_ACTIONS.items()},
}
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
        raise ValueError("填写 Linux 上接入机器狗的网卡名，例如 enp3s0")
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
    label = "赛力斯机器狗"
    provides_motion_feedback = True

    def __init__(self, argv, control=False):
        self.control = control
        self.enabled = False
        self.acrobatic = False
        self.argv = argv
        self._closed = Event()
        self._hello = False
        self.supports_damp = False
        self.supports_sport = False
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
        self._applied_step = None
        self._stationary = 0
        self._next_ping = 0.0
        self._process = None
        self._shutdown_event = Event()
        self._shutdown_code = None
        Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            with subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
                self._process = process
                Thread(target=self._write, args=(process,), daemon=True).start()
                Thread(target=self._read_log, args=(process,), daemon=True).start()
                for line in process.stdout:
                    try:
                        self._frame(line.decode("utf-8", errors="replace"), monotonic())
                    except ValueError as exc:
                        self._invalidate(str(exc))
                if not self._closed.is_set():
                    self._events.put(("通信", f"网关已断开（退出码 {process.wait()}）"))
        except OSError as exc:
            self._events.put(("异常", f"网关启动失败：{exc}"))
        finally:
            self._closed.set()

    def _write(self, process):
        try:
            while True:
                try:
                    _, _, line = self._queue.get(timeout=0.1)
                except Empty:
                    if self._closed.is_set():
                        break
                    continue
                process.stdin.write((line + "\n").encode("ascii"))
                process.stdin.flush()
                if self._closed.is_set() and self._queue.empty():
                    break
        except OSError:
            pass
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass

    def _read_log(self, process):
        for line in process.stderr:
            text = line.decode("utf-8", errors="replace").strip()
            if text:
                self._events.put(("桥接", text[:240]))

    def _invalidate(self, reason):
        self._events.put(("异常", reason))
        with self._lock:
            self._state = None
            self._motors = ()
            self._stationary = 0
            self._confirmed = None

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
        self.acrobatic = False
        self._closed.set()

    def shutdown(self, timeout=2.5):
        """Ask the bridge to stop the robot, wait for that acknowledgement, then close SSH."""
        acknowledged = False
        if self.control and self._hello and not self._closed.is_set():
            self._shutdown_code = None
            self._shutdown_event.clear()
            try:
                while True:
                    try:
                        self._queue.get_nowait()
                    except Empty:
                        break
                self._enqueue(f"STOP {SHUTDOWN_ID}", 0)
                acknowledged = self._shutdown_event.wait(timeout) and self._shutdown_code == 0
            except OSError:
                acknowledged = False
            if not acknowledged:
                self._events.put(("异常", "退出前未收到桥接停止应答"))
        self.close()
        process = self._process
        if process is not None and process.poll() is None:
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    process.kill()
        return acknowledged

    def set_acrobatic(self, enabled):
        if enabled and not self.enabled:
            raise ValueError("请先授权本次会话的行走控制。")
        self.acrobatic = bool(enabled)
        if self._hello and not self._closed.is_set():
            self._enqueue(f"ARM 0 {1 if self.acrobatic else 0}", 1)

    def events(self):
        while not self._events.empty():
            yield self._events.get_nowait()

    def validate_step(self, step):
        if step.mode == "damp":
            if not self.supports_damp:
                raise ValueError("当前桥接不支持阻尼，请更新 Linux 桥接程序。")
            return
        if step.mode == "stand":
            return
        if step.mode == "walk":
            if step.gait in MOVEMENT and step.speed <= MAX_GO2_SPEED and (
                step.gait == "straight" or self.supports_sport
            ):
                return
            raise ValueError("真机行走需使用桥接支持的步态，速度参数须在 0.01–0.50 范围内。")
        if step.mode in VERBS:
            if not self.supports_sport:
                raise ValueError("当前桥接不支持此动作，请更新 Linux 桥接程序。")
            if step.mode in ACROBATIC_MODES and not self.acrobatic:
                raise ValueError("翻滚、倒立和前扑需在「设备连接」单独授权。")
            return
        raise ValueError("当前连接没有此工况对应的接口。")

    def can_sequence(self, step):
        return step.mode in ("stand", "walk", "damp", "crouch", "sit", "balance", "recover")

    @staticmethod
    def requires_stationary(step):
        return step.mode not in ("stand", "walk")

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
            if self.requires_stationary(step) and (self._state is None or not self._state.stopped):
                raise ValueError("请先确认设备静止，再发送动作指令。")
            self._set_pending(command_id, step)
        if step.mode == "walk":
            line = (f"MOVE_GAIT {command_id} {step.gait} {step.speed:.6f}" if self.supports_sport
                    else f"MOVE {command_id} {step.speed:.6f}")
        elif step.mode in ("stand", "damp"):
            line = f"{'STAND' if step.mode == 'stand' else 'DAMP'} {command_id}"
        else:
            args = " ".join(f"{value:.6g}" for value in step.sdk_args)
            line = f"SPORT {command_id} {VERBS[step.mode]} {args}".rstrip()
        if step.mode in ACROBATIC_MODES:
            self._enqueue("ARM 0 1", 1)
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
        self._applied_step = None

    def _frame(self, line, now):
        if not line.startswith("S2 "):
            if line.strip():
                raise ValueError(f"桥接输出了非协议数据：{line.strip()[:80]}")
            return
        fields = line.split()
        if len(fields) < 2:
            raise ValueError("桥接帧缺少类型")
        kind, payload = fields[1], fields[2:]
        with self._lock:
            if kind == "HELLO":
                mode = "control" if self.control else "readonly"
                self._hello = payload[:2] == ["1", mode]
                self.supports_damp = self._hello and self.control and "DAMP" in payload[2:]
                self.supports_sport = self._hello and "SPORT" in payload[2:]
                if not self._hello:
                    raise ValueError("网关版本或权限不匹配")
                self._events.put(("通信", "网关已连接，等待状态"))
            elif self._hello and kind == "L":
                battery, motors = self._parse_low(payload, now)
                self._battery, self._motors = battery, motors
            elif self._hello and kind == "S":
                self._sport(payload, now)
            elif self._hello and kind == "ACK" and len(payload) == 2:
                command_id, code = map(int, payload)
                if command_id == SHUTDOWN_ID:
                    self._shutdown_code = code
                    self._shutdown_event.set()
                    self._events.put(("指令" if code == 0 else "异常",
                                      "退出前桥接已执行停止" if code == 0 else f"退出前桥接停止返回 {code}"))
                elif self._pending and command_id == self._pending[0]:
                    self._ack = command_id if code == 0 else 0
                    self._events.put(("指令" if code == 0 else "异常",
                                      f"指令 #{command_id} 返回 {code}"))
            elif self._hello and kind == "VALUE" and len(payload) == 3:
                command_id, key, value = payload
                if key == "auto_recover" and value in ("0", "1"):
                    self._events.put(("反馈", f"#{int(command_id)} 自动恢复：{'开启' if value == '1' else '关闭'}"))

    @staticmethod
    def _parse_low(payload, now):
        soc, voltage, current, *values = numeric(payload, 63)
        battery = (soc if 0 <= soc <= 100 else None, voltage, current)
        motors = []
        for index, joint in enumerate(SDK_JOINTS):
            temperature, torque, angle, rate, lost = values[5 * index:5 * index + 5]
            motors.append(MotorFeedback(joint, now, temperature, torque, None,
                                        "网关低层反馈 · 温度测点未标注",
                                        angle, rate, int(lost)))
        return battery, tuple(motors)

    def _sport(self, payload, now):
        mode, gait, error, height, yaw, *data = numeric(payload, 24)
        position, velocity, attitude = data[:3], data[3:6], data[6:9]
        speed = hypot(*velocity[:2])
        stopped = speed <= 0.04 and abs(yaw) <= 0.08 and gait == 0
        active_mode = SDK_MODES.get(mode, "unknown")
        fresh_low = self._motors and now - self._motors[0].received_at <= STREAM_TIMEOUT
        fault = f"运动错误码 {int(error)}" if error else ""
        if self._pending and self._ack == self._pending[0]:
            command, step = self._pending
            if step is None:
                matches = stopped
            elif step.mode == "stand":
                matches = stopped and mode in (0, 1, 6) and height >= 0.22
            elif step.mode in CONFIRMED_GO2_MODES and self.can_sequence(step):
                matches = not fault and stopped and mode == CONFIRMED_GO2_MODES[step.mode]
            elif step.mode == "walk":
                matches = not fault and self._matches_walk(step, mode, gait, velocity, attitude[2], yaw)
            else:
                matches = False
            self._stationary = self._stationary + 1 if matches else 0
            if self._stationary >= 3:
                self._confirmed = command
                self._applied_step = step
                self._pending = None
        applied = self._applied_step
        if stopped and mode in (0, 1, 6) and height >= 0.22 and not (applied and applied.mode == "balance"):
            active_mode = "stand"
        applied_gait = "straight"
        if applied and applied.mode == "walk":
            applied_gait = (applied.gait if self._matches_walk(applied, mode, gait, velocity, attitude[2], yaw)
                            else "unknown")
        if not fresh_low and self.enabled:
            fault = fault or "低层反馈超时"
        self._sequence += 1
        self._state = RobotState(
            self._sequence, now, active_mode, "已停止" if stopped else "运动反馈", speed,
            tuple(position), tuple(map(degrees, attitude)), stopped, self._confirmed, fault,
            gait=applied_gait,
            motors=self._motors if fresh_low else (),
            telemetry=LiveStatus(int(mode), int(gait), height, tuple(velocity), yaw, tuple(data[9:12]),
                                 tuple(data[12:15]), tuple(map(int, data[15:])),
                                 self._battery if fresh_low else (None,) * 3),
            accepted_command=self._ack or None,
        )

    @staticmethod
    def _matches_walk(step, mode, gait, velocity, heading, yaw):
        if mode != 3 or gait not in (1, 2, 9):
            return False
        speed = hypot(*velocity[:2])
        tolerance = max(0.01, 0.15 * step.speed)
        if step.gait in ("yaw_left", "yaw_right"):
            sign = MOVEMENT[step.gait][2]
            return speed <= 0.05 and abs(sign * yaw - step.speed) <= tolerance
        if step.gait == "turn" and abs(yaw - step.speed) > tolerance:
            return False
        if step.gait in ("fast", "trot") and gait not in (1, 2):
            return False
        vx, vy = velocity[:2]
        longitudinal = cos(heading) * vx + sin(heading) * vy
        lateral = -sin(heading) * vx + cos(heading) * vy
        target_x, target_y, _ = MOVEMENT[step.gait]
        return (abs(longitudinal - target_x * step.speed) <= tolerance
                and abs(lateral - target_y * step.speed) <= tolerance)
