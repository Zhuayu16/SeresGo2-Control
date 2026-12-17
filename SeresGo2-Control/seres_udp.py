"""赛力斯自研机器狗 SD1 UDP。上位机监听 8090，向机器狗 8091 发指令。"""

from __future__ import annotations

import math
import socket
from collections import deque
from dataclasses import dataclass
from math import hypot, degrees
from queue import SimpleQueue
from threading import Event, Lock, Thread
from time import monotonic

from motion_control import MOTOR_NAMES, MotorFeedback, RobotState

LISTEN_PORT = 8090
COMMAND_PORT = 8091
THERMAL_PORT = 8080
LINK_TIMEOUT = 1.0
PING_INTERVAL = 0.2
STOP_SPEED = 0.04
STOP_YAW = 0.08
QUEUE_LIMIT = 32

GAIT_COMMANDS = {
    "straight": ("cruise", 1, 0, 0),
    "fast": ("fast", 1, 0, 0),
    "reverse": ("reverse", -1, 0, 0),
    "left": ("strafe_left", 0, 1, 0),
    "right": ("strafe_right", 0, -1, 0),
    "yaw_left": ("yaw_left", 0, 0, 1),
    "yaw_right": ("yaw_right", 0, 0, -1),
    "in_place": ("step", 0, 0, 0),
}
ACTION_STATE = {
    "stand": ("stand", "straight"),
    "idle": ("idle", "straight"),
    "slow": ("walk", "straight"),
    "cruise": ("walk", "straight"),
    "fast": ("walk", "fast"),
    "reverse": ("walk", "reverse"),
    "strafe_left": ("walk", "left"),
    "strafe_right": ("walk", "right"),
    "turn_left": ("walk", "turn"),
    "turn_right": ("walk", "turn"),
    "yaw_left": ("walk", "yaw_left"),
    "yaw_right": ("walk", "yaw_right"),
    "step": ("walk", "in_place"),
    "stairs_up": ("stairs", "straight"),
    "stairs_down": ("stairs", "straight"),
}
ACTION_NAMES = {
    "stand": "直立保持", "idle": "待机", "slow": "慢速直行", "cruise": "常速直行",
    "fast": "快速直行", "reverse": "后退", "strafe_left": "左移", "strafe_right": "右移",
    "turn_left": "行进左转", "turn_right": "行进右转", "yaw_left": "原地左转",
    "yaw_right": "原地右转", "step": "原地踏步", "stairs_up": "上楼梯", "stairs_down": "下楼梯",
}
PHASES = frozenset(("executing", "completed", "stopped", "failed"))
PHASE_NAMES = {
    "executing": "执行中", "completed": "已完成", "stopped": "已停止", "failed": "失败",
}
READING_SOURCE = "赛力斯 UDP"
PROTOCOL_JOINTS = (
    ("FL_hip_joint", "左前腿髋关节"), ("FL_calf_joint", "左前腿膝关节"),
    ("FR_hip_joint", "右前腿髋关节"), ("FR_calf_joint", "右前腿膝关节"),
    ("RL_hip_joint", "左后腿髋关节"), ("RL_calf_joint", "左后腿膝关节"),
    ("RR_hip_joint", "右后腿髋关节"), ("RR_calf_joint", "右后腿膝关节"),
)
JOINT_ALIASES = {"hip": "hip", "thigh": "thigh", "knee": "calf", "calf": "calf"}
INTERFACE_MODES = {"stand": ACTION_NAMES["stand"], "walk": "行走", "idle": ACTION_NAMES["idle"]}
INTERFACE_GAITS = {gait: ACTION_NAMES[command[0]] for gait, command in GAIT_COMMANDS.items()}


def interface_step_error(step):
    """空字符串表示该步骤能用 SD1 的 ACTION 下发。"""
    if step.mode in ("stand", "idle"):
        return ""
    if step.mode == "walk" and step.gait in GAIT_COMMANDS:
        return ""
    if step.mode == "walk" and step.gait == "turn":
        return "行进转弯需要同时给出线速度和偏航角速度，当前控制页只有一个速度。"
    return "自研机器狗 UDP 协议没有此工况。"


def format_number(value):
    text = f"{float(value):.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def parse_number(text):
    if text == "":
        return None
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("数值无效")
    return value


def command_line(seq, verb, *fields):
    if type(seq) is not int or not 1 <= seq <= 0xFFFFFFFF:
        raise ValueError("指令序号无效")
    return ",".join(("SD1", "C", str(seq), verb, *fields))


def _joint_name(token):
    leg, _, joint = token.partition("_")
    leg_name = {"fl": "FL", "fr": "FR", "rl": "RL", "rr": "RR"}.get(leg)
    joint_name = JOINT_ALIASES.get(joint)
    if leg_name is None or joint_name is None:
        return None
    name = f"{leg_name}_{joint_name}_joint"
    return name if name in MOTOR_NAMES else None


@dataclass(frozen=True)
class SeresStatus:
    action: str
    phase: str
    velocity: tuple
    yaw_rate: float | None
    battery: tuple
    attitude: tuple = (None, None, None)  # 度；空字段保持 None
    fault: int | None = None


def live_status(state):
    telemetry = getattr(state, "telemetry", None) if state is not None else None
    return telemetry if isinstance(telemetry, SeresStatus) else None


def protocol_motors(motors):
    names = {joint for joint, _name in PROTOCOL_JOINTS}
    return {motor.joint: motor for motor in motors
            if motor.source == READING_SOURCE and motor.joint in names}


def interface_fields(state):
    """SD1 周期帧、电源帧和关节帧。没有这份反馈时返回 None，调用方显示空白。"""
    live = live_status(state)
    if live is None:
        return None
    vx, vy, vyaw = live.velocity
    soc, voltage, current = live.battery
    return {
        "action": ACTION_NAMES.get(live.action, live.action) if live.action else None,
        "phase": PHASE_NAMES.get(live.phase, live.phase) if live.phase else None,
        "vx": vx, "vy": vy, "vyaw": live.yaw_rate if live.yaw_rate is not None else vyaw,
        "attitude": live.attitude, "fault": state.fault or None,
        "soc": soc, "voltage": voltage, "current": current,
        "motors": protocol_motors(state.motors),
    }


class SeresUdpTransport:
    """MotionTransport for the self-developed dog. Network I/O stays on one worker thread."""

    label = "赛力斯自研机器狗 · UDP"
    provides_motion_feedback = True

    def __init__(self, dog_host, command_port=COMMAND_PORT, listen_port=LISTEN_PORT, listen_host="0.0.0.0"):
        host = str(dog_host).strip()
        if not host or any(character.isspace() or character == "," for character in host):
            raise ValueError("填写机器狗地址。")
        self.dog_host = host
        self.command_port = self._port(command_port, "指令端口")
        self.listen_port = self._port(listen_port, "监听端口", allow_ephemeral=True)
        if THERMAL_PORT in (self.command_port, self.listen_port):
            raise ValueError("8080 留给热管理，自研机器狗使用 8090 和 8091。")
        self.listen_host = listen_host
        self.endpoint = (self.dog_host, self.command_port, self.listen_port)
        self.enabled = False
        self._closed = Event()
        self._lock = Lock()
        self._events = SimpleQueue()
        self._outbound = deque()
        self._socket = None
        self.bound_port = None
        self._seq = 0
        self._pending = None
        self._sent_at = 0.0
        self._applied_id = None
        self._ack = None
        self._command_fault = ""
        self._sample = None
        self._sample_at = None
        self._motors = {}
        self._battery = (None, None, None)
        self._battery_at = None
        self._sequence = 0
        self._state = None
        self._link_stop_sent = False
        self._shutdown_seq = None
        self._shutdown_code = None
        self._shutdown_event = Event()
        self._next_ping = 0.0
        Thread(target=self._run, daemon=True).start()

    @staticmethod
    def _port(value, label, allow_ephemeral=False):
        try:
            port = int(value)
        except (TypeError, ValueError):
            port = 0
        if port == 0 and allow_ephemeral:
            return 0
        if not 1 <= port <= 65535:
            raise ValueError(f"{label}须为 1–65535。")
        return port

    @property
    def closed(self):
        return self._closed.is_set()

    def events(self):
        while not self._events.empty():
            yield self._events.get_nowait()

    def linked(self, now):
        with self._lock:
            return self._sample_at is not None and now - self._sample_at <= LINK_TIMEOUT

    def healthy(self, now):
        return not self.closed and self.linked(now)

    def low_snapshot(self, now):
        with self._lock:
            motors = tuple(motor for motor in self._motors.values()
                           if now - motor.received_at <= 1.5)
            battery = self._battery if self._battery_at is not None and now - self._battery_at <= 1.5 else (None, None, None)
        return battery, motors

    def frame_text(self):
        with self._lock:
            sample = self._sample
            battery = self._battery
        if sample is None:
            return ""
        speeds = " / ".join("—" if value is None else format_number(value)
                            for value in (sample["vx"], sample["vy"], sample["vyaw"]))
        power = " / ".join("—" if value is None else format_number(value) for value in battery)
        fault = "—" if sample["fault"] is None else str(sample["fault"])
        return "\n".join((
            f"动作 {sample['action']}    阶段 {sample['phase']}",
            f"速度 vx / vy / vyaw    {speeds}",
            f"故障 {fault}",
            f"电源 soc / 电压 / 电流    {power}",
        ))

    def close(self):
        self.enabled = False
        self._closed.set()
        sock = self._socket
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def shutdown(self, timeout=2.5):
        acknowledged = False
        if not self._closed.is_set() and self._socket is not None:
            self._shutdown_code = None
            self._shutdown_event.clear()
            try:
                with self._lock:
                    self._outbound.clear()
                    self._pending = None
                    self._shutdown_seq = self._take_seq()
                    packet = command_line(self._shutdown_seq, "STOP").encode("utf-8")
                    self._outbound.append(packet)
                acknowledged = self._shutdown_event.wait(timeout) and self._shutdown_code == 0
            except OSError:
                acknowledged = False
            if not acknowledged:
                self._events.put(("异常", "退出前未收到机器狗停止应答"))
            else:
                self._events.put(("指令", "退出前机器狗已执行停止"))
        self.close()
        return acknowledged

    def validate_step(self, step):
        error = interface_step_error(step)
        if error:
            raise ValueError(error)

    def can_sequence(self, step):
        return step.mode in ("stand", "idle") or (step.mode == "walk" and step.gait in GAIT_COMMANDS)

    @staticmethod
    def requires_stationary(step):
        return step.mode in ("stand", "idle")

    def send(self, command_id, step, now):
        if self.closed:
            raise OSError("自研机器狗 UDP 已断开")
        if not self.enabled:
            raise ValueError("请先授权本次会话的行走控制。")
        self.validate_step(step)
        packet, wire = self._action_packet(step)
        with self._lock:
            self._enqueue_locked(packet)
            self._command_fault = ""
            self._pending = [wire, command_id, step, False]
            self._sent_at = now

    def stop(self, command_id, now):
        if self.closed:
            raise OSError("自研机器狗 UDP 已断开")
        with self._lock:
            self._outbound.clear()
            wire = self._take_seq()
            self._enqueue_locked(command_line(wire, "STOP").encode("utf-8"))
            self._command_fault = ""
            self._pending = [wire, command_id, None, False]
            self._sent_at = now

    def poll(self, now):
        with self._lock:
            if self._sample is None:
                return None
            link_lost = self._sample_at is None or now - self._sample_at > LINK_TIMEOUT
            if link_lost and not self._link_stop_sent and not self.closed:
                self._link_stop_sent = True
                wire = self._take_seq()
                self._enqueue_locked(command_line(wire, "STOP").encode("utf-8"))
                self._events.put(("异常", "超过 1 秒没有周期帧，已发送停止"))
            self._publish_locked(now, link_lost)
            return self._state

    def _action_packet(self, step):
        if step.mode == "walk":
            action, vx_sign, vy_sign, yaw_sign = GAIT_COMMANDS[step.gait]
            values = (vx_sign * step.speed, vy_sign * step.speed, yaw_sign * step.speed)
        else:
            action = step.mode
            values = (0, 0, 0)
        with self._lock:
            wire = self._take_seq()
        fields = [action, *(format_number(value) for value in values), "0"]
        return command_line(wire, "ACTION", *fields).encode("utf-8"), wire

    def _take_seq(self):
        self._seq = 1 if self._seq >= 0xFFFFFFFF else self._seq + 1
        return self._seq

    def _enqueue_locked(self, packet):
        if self.closed or len(self._outbound) >= QUEUE_LIMIT:
            raise OSError("自研机器狗 UDP 发送队列已满或连接已关闭")
        self._outbound.append(packet)

    def _run(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((self.listen_host, self.listen_port))
            sock.settimeout(0.05)
            self._socket = sock
            self.bound_port = sock.getsockname()[1]
            self._events.put(("通信", f"正在监听 {self.listen_host}:{self.bound_port}，指令发往 {self.dog_host}:{self.command_port}"))
            while not self._closed.is_set():
                self._flush(sock)
                self._ping(sock)
                try:
                    data, _source = sock.recvfrom(4096)
                except TimeoutError:
                    continue
                except OSError:
                    break
                self._ingest(data, monotonic())
        except OSError as exc:
            self._events.put(("异常", f"自研机器狗 UDP 打开失败：{exc}"))
        finally:
            self._closed.set()
            try:
                sock.close()
            except OSError:
                pass

    def _flush(self, sock):
        while not self._closed.is_set():
            with self._lock:
                if not self._outbound:
                    return
                packet = self._outbound.popleft()
            try:
                sock.sendto(packet, (self.dog_host, self.command_port))
            except OSError as exc:
                self._events.put(("异常", f"指令发送失败：{exc}"))
                self._closed.set()
                return

    def _ping(self, sock):
        now = monotonic()
        if now < self._next_ping or self._closed.is_set():
            return
        self._next_ping = now + PING_INTERVAL
        with self._lock:
            wire = self._take_seq()
        try:
            sock.sendto(command_line(wire, "PING").encode("ascii"), (self.dog_host, self.command_port))
        except OSError as exc:
            self._events.put(("异常", f"心跳发送失败：{exc}"))
            self._closed.set()

    def _ingest(self, data, now):
        if len(data) > 1200:
            self._note_bad("报文超过 1200 字节")
            return
        try:
            text = data.decode("utf-8").strip()
            fields = text.split(",")
            if len(fields) < 3 or fields[0] != "SD1":
                raise ValueError("非 SD1 报文")
            kind = fields[1]
            if kind == "A":
                self._ack_frame(fields, now)
            elif kind == "T":
                self._telemetry(fields, now)
            elif kind == "J":
                self._joint(fields, now)
            elif kind == "P":
                self._power(fields, now)
            else:
                raise ValueError(f"未知报文 {kind}")
        except (UnicodeError, ValueError) as exc:
            self._note_bad(str(exc))

    def _note_bad(self, reason):
        self._events.put(("异常", f"丢弃 UDP 报文：{reason}"[:180]))

    def _ack_frame(self, fields, now):
        if len(fields) < 4:
            raise ValueError("应答字段不足")
        wire = int(fields[2])
        code = int(fields[3])
        reason = fields[4] if len(fields) > 4 else ""
        if "," in reason or any(character.isspace() for character in reason):
            raise ValueError("应答原因含有空格或逗号")
        with self._lock:
            if wire == self._shutdown_seq:
                self._shutdown_code = code
                self._shutdown_event.set()
                return
            pending = self._pending
            if pending is None or wire != pending[0]:
                return
            if code == 0:
                pending[3] = True
                self._ack = pending[1]
                self._consider_locked(now)
                self._events.put(("指令", f"机器狗已接受指令 #{pending[1]}"))
            else:
                command_id = pending[1]
                self._pending = None
                self._command_fault = f"指令被拒绝：{reason or code}"
                self._events.put(("异常", f"机器狗拒绝指令 #{command_id}：{reason or code}"))

    def _telemetry(self, fields, now):
        if len(fields) != 13:
            raise ValueError("周期帧字段数量不符")
        action, phase = fields[4], fields[5]
        if phase not in PHASES:
            raise ValueError("周期帧阶段无效")
        fault = parse_number(fields[12])
        if fault is not None and (type(fault) is float and not fault.is_integer()):
            raise ValueError("故障码须为整数")
        sample = {
            "seq": int(fields[2]), "t_ms": parse_number(fields[3]), "action": action, "phase": phase,
            "vx": parse_number(fields[6]), "vy": parse_number(fields[7]), "vyaw": parse_number(fields[8]),
            "roll": parse_number(fields[9]), "pitch": parse_number(fields[10]), "yaw": parse_number(fields[11]),
            "fault": None if fault is None else int(fault),
        }
        if sample["seq"] < 1:
            raise ValueError("周期序号无效")
        with self._lock:
            self._sample = sample
            self._sample_at = now
            self._link_stop_sent = False
            self._sequence += 1
            self._consider_locked(now)

    def _joint(self, fields, now):
        if len(fields) != 10:
            raise ValueError("关节帧字段数量不符")
        joint = _joint_name(fields[4])
        if joint is None:
            raise ValueError(f"未知关节 {fields[4]}")
        values = [parse_number(fields[index]) for index in range(5, 10)]
        motor = MotorFeedback(joint, now, values[1], values[0], values[2], "赛力斯 UDP", values[3], values[4])
        with self._lock:
            self._motors[joint] = motor

    def _power(self, fields, now):
        if len(fields) != 7:
            raise ValueError("电源帧字段数量不符")
        voltage, current, soc = (parse_number(fields[index]) for index in range(4, 7))
        if soc is not None and not 0 <= soc <= 100:
            soc = None
        with self._lock:
            self._battery = (soc, voltage, current)
            self._battery_at = now

    def _consider_locked(self, now):
        pending = self._pending
        sample = self._sample
        if not pending or not pending[3] or sample is None or self._sample_at is None:
            return
        if self._sample_at < self._sent_at:
            return
        if self._matches(pending[2], sample):
            self._applied_id = pending[1]
            self._pending = None

    def _matches(self, step, sample):
        if sample["fault"] not in (None, 0) or sample["phase"] == "failed":
            return False
        if step is None:
            return self._settled(sample) and sample["phase"] in ("stopped", "completed")
        expected = step.mode if step.mode != "walk" else GAIT_COMMANDS[step.gait][0]
        if sample["action"] != expected:
            return False
        if step.mode in ("stand", "idle"):
            return self._settled(sample) and sample["phase"] in ("executing", "stopped", "completed")
        return self._walk_matches(step, sample)

    def _walk_matches(self, step, sample):
        if sample["phase"] != "executing" or sample["fault"] not in (None, 0):
            return False
        if sample["action"] != GAIT_COMMANDS[step.gait][0]:
            return False
        tolerance = max(0.01, 0.15 * step.speed)
        vx, vy, vyaw = sample["vx"], sample["vy"], sample["vyaw"]
        planar = hypot(vx or 0, vy or 0)
        if step.gait in ("yaw_left", "yaw_right"):
            sign = 1 if step.gait == "yaw_left" else -1
            return planar <= 0.05 and vyaw is not None and abs(sign * vyaw - step.speed) <= tolerance
        if step.gait == "in_place":
            return planar <= 0.05 and (vyaw is None or abs(vyaw) <= STOP_YAW)
        _action, vx_sign, vy_sign, _yaw_sign = GAIT_COMMANDS[step.gait]
        if vx_sign:
            return vx is not None and abs(vx - vx_sign * step.speed) <= tolerance and abs(vy or 0) <= tolerance
        if vy_sign:
            return vy is not None and abs(vy - vy_sign * step.speed) <= tolerance and abs(vx or 0) <= tolerance
        return False

    @staticmethod
    def _settled(sample):
        if None in (sample["vx"], sample["vy"], sample["vyaw"]):
            return False
        return hypot(sample["vx"], sample["vy"]) <= STOP_SPEED and abs(sample["vyaw"]) <= STOP_YAW

    def _publish_locked(self, now, link_lost):
        sample = self._sample
        mode, gait = ACTION_STATE.get(sample["action"], ("idle", "straight"))
        settled = self._settled(sample) and sample["phase"] in ("stopped", "completed")
        if sample["action"] in ("stand", "idle") and self._settled(sample) and sample["phase"] != "failed":
            settled = True
        speed = hypot(sample["vx"] or 0, sample["vy"] or 0)
        fault = self._command_fault
        if sample["fault"] not in (None, 0):
            fault = f"故障 {sample['fault']}"
        elif sample["phase"] == "failed":
            fault = fault or "动作失败"
        if link_lost:
            fault = "链路中断"
            settled = False
        attitude = tuple(None if value is None else degrees(value)
                         for value in (sample["roll"], sample["pitch"], sample["yaw"]))
        rendered = tuple(0.0 if value is None else value for value in attitude)
        received = now if link_lost else self._sample_at
        motors = tuple(self._motors.values())
        self._state = RobotState(
            self._sequence, received, mode, ACTION_NAMES.get(sample["action"], sample["action"]),
            speed, (0.0, 0.0, 0.0), rendered, settled, self._applied_id, fault, gait,
            motors, SeresStatus(sample["action"], sample["phase"],
                                (sample["vx"], sample["vy"], sample["vyaw"]), sample["vyaw"], self._battery,
                                attitude, sample["fault"]),
            self._ack,
        )
