"""Regression checks at the real-transport boundary, without robot hardware."""

import sys
import tempfile
import time
import unittest
from pathlib import Path

from journal import Journal
from motion_control import Runner, Scenario, Step
from project_inputs import enabled_channels, temperatures
from sdk_transport import SDKTransport, bridge_command

MOCK_BRIDGE = r'''
import sys
print("S2 HELLO 1 " + sys.argv[1], flush=True)
velocity = 0
lateral = 0
yaw = 0
damp = False
pose = 1
armed = False
for line in sys.stdin.buffer:
    if line.endswith(b"\r\n"):
        raise ValueError("bridge protocol expects LF")
    command = line.decode("ascii").split()
    if command[0] == "DAMP":
        damp = True
        velocity = 0
        print("S2 ACK " + command[1] + " 0", flush=True)
        continue
    if command[0] == "ARM":
        armed = command[2] == "1"
        print("S2 ACK " + command[1] + " 0", flush=True)
        continue
    if command[0] == "SPORT":
        if command[2] in ("FrontFlip", "BackFlip", "LeftFlip", "FrontPounce", "HandStand"):
            assert armed
        else:
            assert command[2] in ("Hello", "Sit")
        assert not velocity and not lateral
        if command[2] == "Sit":
            pose = 10
        print("S2 ACK " + command[1] + " 0", flush=True)
        continue
    if command[0] == "MOVE":
        velocity = float(command[2])
        print("S2 ACK " + command[1] + " 0", flush=True)
        continue
    if command[0] == "MOVE_GAIT":
        assert command[2] == "left"
        lateral = float(command[3])
        print("S2 ACK " + command[1] + " 0", flush=True)
        continue
    if command[0] == "STOP":
        velocity = 0
        lateral = 0
        print("S2 ACK " + command[1] + " 0", flush=True)
        continue
    if command[0] == "PING":
        print("S2 L 67 29 1.2 " + " ".join(f"{i+40} -1.23 0.4 0.2 0" for i in range(12)), flush=True)
        moving = bool(velocity or lateral or yaw)
        state = [7 if damp else 3 if moving else pose, int(moving), 0, 0.33, yaw]
        state += [0, 0, 0.33, velocity, lateral, 0]
        state += [0] * 9 + [12, 13, 14, 15]
        print("S2 S " + " ".join(map(str, state)), flush=True)
'''


class SDKTransportTests(unittest.TestCase):
    def start_bridge(self, control, damp=False, sport=False):
        mode = "control" if control else "readonly"
        transport = SDKTransport([sys.executable, "-u", "-c", MOCK_BRIDGE,
                                  mode + (" DAMP" if damp else "") + (" SPORT" if sport else "")], control)
        self.addCleanup(transport.close)
        return transport, Runner(transport)

    def wait_until(self, runner, ready):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            runner.tick(time.monotonic())
            if ready():
                return
            time.sleep(0.02)
        self.fail(runner.message)

    def test_readonly_telemetry_and_joint_order(self):
        transport, runner = self.start_bridge(False)
        self.wait_until(runner, lambda: runner.state is not None)
        self.assertFalse(runner.can_switch(time.monotonic()))
        self.assertFalse(runner.can_stop(time.monotonic()))
        self.assertEqual(runner.state.telemetry.battery, (67, 29, 1.2))
        samples = {item.joint: item for item in runner.state.motors}
        self.assertEqual(samples["FL_hip_joint"].temperature, 43)
        self.assertEqual(samples["RL_calf_joint"].temperature, 51)
        self.assertIsNone(samples["FR_hip_joint"].current)
        transport.close()
        runner.tick(time.monotonic())
        self.assertIsNone(runner.state)
        self.assertEqual(transport.low_snapshot(time.monotonic())[1], ())

    def test_move_and_stop_wait_for_measured_feedback(self):
        transport, runner = self.start_bridge(True)
        self.wait_until(runner, lambda: runner.state is not None)
        transport.enabled = True
        runner.switch(Step("walk", 0.3, 1), time.monotonic())
        self.assertEqual(runner.phase, "waiting")
        self.wait_until(runner, lambda: runner.phase == "switched")
        self.assertTrue(runner.manual_motion)
        runner.cancel(time.monotonic())
        self.assertEqual(runner.phase, "stopping")
        self.wait_until(runner, lambda: runner.phase == "cancelled")
        self.assertFalse(runner.stop_unconfirmed)
        with self.assertRaises(ValueError):
            runner.switch(Step("walk", 0.6, 1), time.monotonic())

    def test_bridge_profile_rejects_shell_injection(self):
        with self.assertRaises(ValueError):
            bridge_command("operator@host", "/opt/bridge;pwd", "eth0", False)
        with self.assertRaises(ValueError):
            bridge_command("-oProxyCommand=whoami", "/opt/bridge", "eth0", False)

    def test_damp_waits_for_mode_feedback_and_requires_bridge_support(self):
        old, runner = self.start_bridge(True)
        self.wait_until(runner, lambda: runner.state is not None)
        old.enabled = True
        with self.assertRaisesRegex(ValueError, "当前桥接不支持阻尼"):
            runner.switch(Step("damp", 0, 1), time.monotonic())
        transport, runner = self.start_bridge(True, damp=True)
        self.wait_until(runner, lambda: runner.state is not None)
        transport.enabled = True
        runner.switch(Step("damp", 0, 1), time.monotonic())
        self.assertEqual(runner.phase, "waiting")
        self.wait_until(runner, lambda: runner.phase == "switched")
        self.assertEqual(runner.state.telemetry.mode, 7)
        self.assertTrue(runner.state.stopped)

    def test_sport_ack_only_action_waits_for_operator_stop(self):
        transport, runner = self.start_bridge(True, sport=True)
        self.wait_until(runner, lambda: runner.state is not None)
        transport.enabled = True
        runner.switch(Step("hello", 0, 1), time.monotonic())
        self.wait_until(runner, lambda: runner.phase == "observing")
        self.assertFalse(runner.can_start(time.monotonic()))
        self.assertIsNone(runner.state.applied_command)
        runner.cancel(time.monotonic())
        self.wait_until(runner, lambda: runner.phase == "cancelled")

    def test_sport_sit_waits_for_measured_mode(self):
        transport, runner = self.start_bridge(True, sport=True)
        self.wait_until(runner, lambda: runner.state is not None)
        transport.enabled = True
        runner.switch(Step("sit", 0, 1), time.monotonic())
        self.assertEqual(runner.phase, "waiting")
        self.wait_until(runner, lambda: runner.phase == "switched")
        self.assertEqual(runner.state.mode, "sit")

    def test_lateral_motion_uses_directional_feedback(self):
        transport, runner = self.start_bridge(True, sport=True)
        self.wait_until(runner, lambda: runner.state is not None)
        transport.enabled = True
        step = Step("walk", 0.2, 1, "left")
        self.assertFalse(transport._matches_walk(step, 3, 1, (0, -0.2, 0), 0, 0))
        runner.switch(step, time.monotonic())
        self.wait_until(runner, lambda: runner.phase == "switched")
        self.assertEqual(runner.state.gait, "left")

    def test_sequence_stops_and_waits_for_feedback_before_sitting(self):
        transport, runner = self.start_bridge(True, sport=True)
        self.wait_until(runner, lambda: runner.state is not None)
        transport.enabled = True
        steps = (Step("walk", 0.2, 1, "left"), Step("sit", 0, 1))
        runner.start(Scenario("左移后坐下", steps), time.monotonic())
        self.wait_until(runner, lambda: runner.phase == "running" and runner.index == 1)
        self.assertEqual(runner.state.mode, "sit")
        self.assertTrue(any("切换工况前停止步态，已确认设备停止" in entry for _, entry in runner.events))

    def test_flip_requires_separate_authorization(self):
        transport, runner = self.start_bridge(True, sport=True)
        self.wait_until(runner, lambda: runner.state is not None)
        transport.enabled = True
        with self.assertRaisesRegex(ValueError, "单独授权"):
            runner.switch(Step("front_flip", 0, 1), time.monotonic())
        transport.set_acrobatic(True)
        runner.switch(Step("front_flip", 0, 1), time.monotonic())
        self.wait_until(runner, lambda: runner.phase == "observing")

    def test_shutdown_waits_for_stop_acknowledgement(self):
        transport, runner = self.start_bridge(True)
        self.wait_until(runner, lambda: runner.state is not None)
        transport.enabled = True
        self.assertTrue(transport.shutdown(timeout=2))
        self.assertTrue(transport.closed)
        self.assertTrue(any(detail == "退出前桥接已执行停止" for _, detail in transport.events()))

    def test_non_protocol_frames_invalidate_state_and_stay_logged(self):
        script = r'''
import sys
print("bridge log", file=sys.stderr, flush=True)
print("S2 HELLO 1 control", flush=True)
phase = 0
low = "S2 L 67 29 1.2 " + " ".join("40 0 0 0 0" for _ in range(12))
sport = "S2 S " + " ".join(["1", "0", "0", "0.33", "0"] + ["0"] * 19)
for line in sys.stdin.buffer:
    command = line.decode("ascii").split()
    if not command or command[0] != "PING":
        continue
    phase += 1
    if phase == 1:
        print(low, flush=True)
        print(sport, flush=True)
    else:
        print("not-a-frame", flush=True)
        print("also-bad", flush=True)
'''
        transport = SDKTransport([sys.executable, "-u", "-c", script, "control"], True)
        self.addCleanup(transport.close)
        runner = Runner(transport)
        seen = []

        def connected():
            seen.extend(transport.events())
            return runner.state is not None and any(kind == "桥接" and detail == "bridge log" for kind, detail in seen)

        self.wait_until(runner, connected)
        self.wait_until(runner, lambda: runner.state is None)
        seen.extend(transport.events())
        errors = [detail for kind, detail in seen if kind == "异常"]
        self.assertGreaterEqual(len(errors), 2)
        self.assertTrue(all(detail.startswith("桥接输出了非协议数据") for detail in errors))


class InputAndJournalTests(unittest.TestCase):
    def test_invalid_temperature_does_not_shift_channels(self):
        self.assertEqual(temperatures("<31.1>,OPEN,100000,32.5"), (31.1, None, None, 32.5))
        self.assertEqual([signal["ch"] for signal in enabled_channels()], [1, 2, 3, 4])

    def test_log_survives_reopen_and_supports_filters(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.sqlite3"
            journal = Journal(path)
            journal.append("2026-11-18T12:00:00+08:00", "Go2", "异常", "DDS 断开")
            journal.append("2026-11-18T12:00:01+08:00", "模拟器", "通信", "重新连接")
            self.assertEqual(Journal(path).query("异常", "DDS")[0][-1], "DDS 断开")
            self.assertEqual(Journal(path).query("异常", "模拟器"), [])
