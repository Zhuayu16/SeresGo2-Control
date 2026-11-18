"""工况配置、设备接口和测试执行。此模块不依赖 GUI。"""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol

MODES = {
    "stand": "直立",
    "walk": "行走",
    "idle": "待机",
    "jump": "跳跃步态",
}
GAITS = {
    "straight": "慢走", "fast": "快走", "turn": "转弯", "in_place": "原地踏步",
}
MAX_DEMO_SPEED = 2.0


@dataclass(frozen=True)
class Step:
    mode: str
    speed: float
    duration: int
    gait: str = "straight"

    def __post_init__(self):
        if self.mode not in MODES:
            raise ValueError("未知运动模式")
        if type(self.duration) is not int or not 1 <= self.duration <= 600:
            raise ValueError("每步持续时间须为 1–600 秒")
        if type(self.speed) not in (int, float) or not math.isfinite(self.speed):
            raise ValueError("速度须为有效数字")
        if self.mode == "walk":
            if self.gait not in GAITS:
                raise ValueError("未知步态")
            if not 0.01 <= self.speed <= MAX_DEMO_SPEED:
                raise ValueError(f"演示行走速度须为 0.01–{MAX_DEMO_SPEED:.2f} m/s")
        elif self.speed != 0 or self.gait != "straight":
            raise ValueError("步态和速度字段只用于行走工况")


@dataclass(frozen=True)
class Scenario:
    name: str
    steps: tuple[Step, ...]
    repeat: int = 1

    def __post_init__(self):
        if not isinstance(self.name, str) or not 1 <= len(self.name.strip()) <= 60:
            raise ValueError("用例名称须为 1–60 个字符")
        if not isinstance(self.steps, tuple) or not 1 <= len(self.steps) <= 30:
            raise ValueError("用例须包含 1–30 个步骤")
        if any(not isinstance(step, Step) for step in self.steps):
            raise ValueError("用例包含无效步骤")
        if type(self.repeat) is not int or not 1 <= self.repeat <= 20:
            raise ValueError("循环次数须为 1–20")


PRESETS = (
    Scenario("直立检查", (Step("stand", 0, 3),)),
    Scenario("恒速行走", (Step("walk", 0.30, 8),)),
    Scenario("待机记录", (Step("idle", 0, 5),)),
    Scenario("跳跃步态演示", (Step("jump", 0, 3),)),
    Scenario("直立 → 行走 → 待机", (
        Step("stand", 0, 2), Step("walk", 0.30, 5), Step("idle", 0, 2),
    )),
)


class ScenarioStore:
    """只保存用户用例。保存失败时保留原文件及内存数据。"""

    def __init__(self, path: Path):
        self.path = path
        self.items: dict[str, Scenario] = {}

    def load(self):
        if not self.path.exists():
            self.items = {}
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if type(data["version"]) is not int or data["version"] != 1:
                raise ValueError("不支持该用例文件版本")
            if not isinstance(data["scenarios"], list):
                raise TypeError("不支持该用例文件格式")
            items = {}
            for item in data["scenarios"]:
                case = Scenario(
                    item["name"], tuple(Step(**step) for step in item["steps"]),
                    item["repeat"],
                )
                if case.name in items:
                    raise ValueError("用例名称重复")
                items[case.name] = case
        except (TypeError, KeyError, ValueError) as exc:
            raise ValueError(f"无法读取用例文件：{exc}") from exc
        self.items = items

    def save(self, scenario: Scenario, previous_name: str | None = None):
        items = dict(self.items)
        if previous_name is not None:
            items.pop(previous_name, None)
        if scenario.name in items:
            raise ValueError("已有同名用例，请更换名称")
        items[scenario.name] = scenario
        self._write(items)

    def delete(self, name: str):
        items = dict(self.items)
        del items[name]
        self._write(items)

    def _write(self, items: dict[str, Scenario]):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent, delete=False,
            ) as temp:
                temp_path = Path(temp.name)
                json.dump(
                    {"version": 1, "scenarios": [asdict(case) for case in items.values()]},
                    temp, ensure_ascii=False, indent=2, allow_nan=False,
                )
            os.replace(temp_path, self.path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        self.items = items


MOTOR_NAMES = {
    f"{leg}_{joint}_joint": f"{leg_name} · {joint_name}"
    for leg, leg_name in (("FL", "左前腿"), ("FR", "右前腿"), ("RL", "左后腿"), ("RR", "右后腿"))
    for joint, joint_name in (("hip", "髋关节"), ("thigh", "大腿关节"), ("calf", "膝关节"))
}


@dataclass(frozen=True)
class MotorFeedback:
    joint: str  # URDF joint name. Missing measurements remain None.
    received_at: float  # Original acquisition time on the poll(now) monotonic clock.
    temperature: float | None = None  # °C, source must specify winding/casing if known.
    torque: float | None = None  # N·m, signed about the URDF joint axis.
    current: float | None = None  # A
    source: str = "设备反馈"
    angle: float | None = None  # rad
    angular_velocity: float | None = None  # rad/s
    lost: int | None = None

    def __post_init__(self):
        if self.joint not in MOTOR_NAMES:
            raise ValueError("未知电机关节")
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("电机反馈需要标明数据来源")
        values = (self.received_at, self.temperature, self.torque, self.current, self.angle, self.angular_velocity)
        for value in values:
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
                raise ValueError("电机反馈需要有限数值")
        if self.received_at is None:
            raise ValueError("电机反馈需要采集时间")


@dataclass(frozen=True)
class RobotState:
    sequence: int  # 新样本编号，适配器在实例存续期间保持递增。
    received_at: float  # 与 poll(now) 相同的单调时钟。重复读取旧样本时保留原时间。
    mode: str
    motion: str
    speed: float
    position: tuple[float, float, float]
    attitude: tuple[float, float, float]  # 横滚、俯仰、偏航，界面以度显示。
    stopped: bool
    applied_command: int | None = None
    fault: str = ""
    gait: str = "straight"
    motors: tuple[MotorFeedback, ...] = ()
    telemetry: object | None = None


class MotionTransport(Protocol):
    """项目方协议适配点。方法非阻塞。网络 I/O 放在适配器自己的工作线程。

    poll 返回最新样本，未连接时返回 None。send/stop 提交命令，
    失败时抛出 OSError 或 ValueError。applied_command 由设备反馈确认，
    如协议无命令 ID，由适配器基于发送后收到的状态建立匹配。
    stop 应清除尚未发送的运动命令。
    """

    label: str

    def poll(self, now: float) -> RobotState | None: ...
    def send(self, command_id: int, step: Step, now: float) -> None: ...
    def stop(self, command_id: int, now: float) -> None: ...


class SimulatedTransport:
    label = "模拟设备"

    def __init__(self):
        self.connected = True
        self._state = RobotState(0, 0, "idle", "待机", 0, (0, 0, 0), (0, 0, 0), True)
        self._pending: tuple[float, int, Step | None] | None = None
        self._last_poll: float | None = None
        self._motor_temperatures = {name: 28.0 for name in MOTOR_NAMES}

    def _motors(self, state, now, elapsed):
        samples = []
        moving = state.mode in ("walk", "jump")
        load = (1.0 + state.speed * 0.6) if moving else 0.35 if state.mode == "stand" else 0.05
        for index, joint in enumerate(MOTOR_NAMES):
            joint_index = index % 3
            phase = now * (10 if state.gait == "fast" else 7) + (index // 3) * math.pi
            wave = math.sin(phase + joint_index * 0.65) if moving else 0.0
            torque = load * (1.3, 4.5, -5.0)[joint_index] * (1 + 0.55 * wave)
            current = abs(torque) / 1.4 + 0.15
            target = 28 + current * current * 0.9
            old = self._motor_temperatures[joint]
            temperature = target + (old - target) * math.exp(-max(0, elapsed) / 80)
            self._motor_temperatures[joint] = temperature
            samples.append(MotorFeedback(joint, now, temperature, torque, current, "模拟数据"))
        return tuple(samples)

    def poll(self, now: float) -> RobotState | None:
        if not self.connected:
            self._pending = None
            self._last_poll = None
            return None
        state = self._state
        elapsed = 0 if self._last_poll is None else now - self._last_poll
        x, y, z = state.position
        roll, pitch, yaw = state.attitude
        if state.mode == "walk" and state.gait == "turn":
            yaw = (yaw + elapsed * 40 + 180) % 360 - 180
        heading = math.radians(yaw)
        if state.mode == "walk":
            roll = 1.4 * math.sin(now * 12)
            pitch = 0.8 * math.cos(now * 12)
        elif state.mode == "jump":
            z = abs(math.sin(now * 6)) * 0.15
        else:
            roll = pitch = z = 0
        state = replace(
            state, position=(x + elapsed * state.speed * math.cos(heading),
                             y + elapsed * state.speed * math.sin(heading), z),
            attitude=(roll, pitch, yaw),
        )
        self._last_poll = now
        if self._pending and now >= self._pending[0]:
            _, command_id, step = self._pending
            mode = step.mode if step else "idle"
            gait = step.gait if step else "straight"
            state = replace(
                state, applied_command=command_id, mode=mode,
                speed=step.speed if step and gait != "in_place" else 0, gait=gait,
                motion={"idle": "待机", "stand": "保持站立", "walk": "行走中",
                        "jump": "步态演示中"}[mode] if mode != "walk" else GAITS[gait],
                stopped=mode in ("idle", "stand"),
            )
            self._pending = None
        self._state = replace(state, sequence=state.sequence + 1, received_at=now,
                              motors=self._motors(state, now, elapsed))
        return self._state

    def send(self, command_id: int, step: Step, now: float):
        if not self.connected:
            raise OSError("模拟设备已断开")
        self._pending = now + 0.30, command_id, step

    def stop(self, command_id: int, now: float):
        if not self.connected:
            raise OSError("模拟设备已断开")
        self._pending = now + 0.20, command_id, None


class Runner:
    ACTIVE = ("waiting", "running", "stopping")
    SIGNAL_TIMEOUT = 1.5
    COMMAND_TIMEOUT = 4.0

    def __init__(self, transport: MotionTransport):
        self.transport = transport
        self.phase = "ready"
        self.state: RobotState | None = None
        self.scenario: Scenario | None = None
        self.index = 0
        self.completed = 0
        self.message = "等待选择用例"
        self.events: list[tuple[str, str]] = []
        self._command = 0
        self._sent_sequence = -1
        self._sent_at = 0.0
        self._until = 0.0
        self._stop_result = "done"
        self._switch_only = False
        self.stop_unconfirmed = False

    @property
    def active(self) -> bool:
        return self.phase in self.ACTIVE

    @property
    def manual_motion(self) -> bool:
        return self.phase == "switched" and self._step.mode not in ("stand", "idle")

    @property
    def total(self) -> int:
        return len(self.scenario.steps) * self.scenario.repeat if self.scenario else 0

    def progress(self, now: float) -> int:
        if not self.total:
            return 0
        fraction = 0.0
        if self.phase == "running":
            fraction = 1 - min(1.0, max(0.0, (self._until - now) / self._step.duration))
        return round(100 * (self.completed + fraction) / self.total)

    def can_start(self, now: float) -> bool:
        return (
            self.can_switch(now) and self.state.stopped
        )

    def can_switch(self, now: float) -> bool:
        return (
            not self.active and not self.stop_unconfirmed
            and getattr(self.transport, "enabled", True)
            and self._fresh(now) and not self.state.fault
            and (self.phase != "failed" or self.state.stopped)
        )

    def can_stop(self, now: float) -> bool:
        return self.phase in ("waiting", "running") or (
            not self.active and self._fresh(now)
            and (self.stop_unconfirmed or self.manual_motion
                 or (getattr(self.transport, "enabled", True) and not self.state.stopped))
        )

    def start(self, scenario: Scenario, now: float):
        if not self.can_start(now):
            raise ValueError("开始测试前需要收到设备已停止且无故障的实时状态")
        validate = getattr(self.transport, "validate_step", None)
        if validate is not None:
            for step in scenario.steps:
                validate(step)
        self._switch_only = False
        self.scenario = scenario
        self.index = self.completed = 0
        self._record("执行", f"开始「{scenario.name}」，共 {self.total} 步")
        self._send_step(now)

    def switch(self, step: Step, now: float):
        if not self.can_switch(now):
            raise ValueError("请等待可用的设备反馈或当前命令结束")
        validate = getattr(self.transport, "validate_step", None)
        if validate is not None:
            validate(step)
        self._switch_only = True
        self.scenario = Scenario(MODES[step.mode], (step,))
        self.index = self.completed = 0
        self._record("执行", f"切换至{MODES[step.mode]}工况")
        self._send_step(now)

    def cancel(self, now: float):
        if self.can_stop(now):
            self._stop("cancelled", now, "操作员请求停止")

    def tick(self, now: float):
        try:
            self.state = self.transport.poll(now)
        except (OSError, ValueError):
            self.state = None
        if not self.active and not self.manual_motion:
            return
        if self.phase == "stopping":
            if self._confirmed(now) and self.state.stopped:
                self.stop_unconfirmed = False
                self.phase = "failed" if self.state.fault else self._stop_result
                text = f"{self.message}，已确认设备停止"
                if self.state.fault:
                    text += f"。设备故障：{self.state.fault}"
                self._record("反馈", text)
            elif now >= self._until:
                self.phase = "failed"
                self._record("异常", "停止指令超时，设备停止状态未确认")
            return
        if not self._fresh(now) or self.state.fault:
            reason = self.state.fault if self._fresh(now) else "设备反馈中断或超时"
            self._stop("failed", now, reason)
            return
        if self.phase == "waiting":
            if self._confirmed(now) and self._matches_step():
                if self._switch_only:
                    self.phase = "switched"
                    self.completed = 1
                else:
                    self.phase = "running"
                    self._until = now + self._step.duration
                self._record("反馈", f"第 {self.index + 1} 步已进入{MODES[self._step.mode]}工况")
            elif now >= self._until:
                self._stop("failed", now, "等待工况反馈超时")
        elif not self._matches_step():
            self._stop("failed", now, "设备状态偏离当前工况")
        elif self.phase == "running" and now >= self._until:
            self.completed += 1
            self._record("执行", f"第 {self.completed} 步完成")
            if self.completed == self.total:
                self._stop("done", now, "用例运行完成")
            else:
                self.index = self.completed
                self._send_step(now)

    def _fresh(self, now: float) -> bool:
        return self.state is not None and 0 <= now - self.state.received_at <= self.SIGNAL_TIMEOUT

    def _confirmed(self, now: float) -> bool:
        return (
            self._fresh(now) and self._sent_at < self.state.received_at <= self._until
            and self.state.sequence > self._sent_sequence
            and self.state.applied_command == self._command
        )

    def _matches_step(self) -> bool:
        step = self._step
        if self.state.mode != step.mode:
            return False
        if step.mode == "walk":
            if self.state.gait != step.gait:
                return False
            if step.gait == "in_place":
                return not self.state.stopped and abs(self.state.speed) <= 0.05
            tolerance = max(0.01, 0.15 * step.speed)
            return (
                not self.state.stopped and self.state.speed > 0
                and abs(self.state.speed - step.speed) <= tolerance
            )
        if step.mode in ("stand", "idle"):
            return self.state.stopped
        return not self.state.stopped

    @property
    def _step(self):
        return self.scenario.steps[self.index % len(self.scenario.steps)]

    def _send_step(self, now: float):
        step = self._step
        self._command += 1
        self._sent_at = now
        self._sent_sequence = self.state.sequence if self.state is not None else -1
        try:
            self.transport.send(self._command, step, now)
        except (OSError, ValueError) as exc:
            self._stop("failed", now, f"工况指令发送失败：{exc}")
            return
        self.phase = "waiting"
        self._until = now + self.COMMAND_TIMEOUT
        details = [MODES[step.mode]]
        if step.mode == "walk":
            details.extend((GAITS[step.gait], f"{step.speed:.2f} m/s"))
        if not self._switch_only:
            details.append(f"{step.duration} s")
        self._record("指令", f"第 {self.index + 1} 步 · " + " · ".join(details))

    def _stop(self, result: str, now: float, message: str):
        self._record("异常" if result == "failed" else "执行", message)
        self._stop_result = result
        self.stop_unconfirmed = True
        self._command += 1
        self._sent_at = now
        self._sent_sequence = self.state.sequence if self.state is not None else -1
        try:
            self.transport.stop(self._command, now)
        except (OSError, ValueError) as exc:
            self.phase = "failed"
            self._record("异常", f"停止指令发送失败，设备停止状态未确认：{exc}")
            return
        self.phase = "stopping"
        self._until = now + self.COMMAND_TIMEOUT

    def _record(self, category: str, text: str):
        self.message = text
        self.events.append((category, text))
