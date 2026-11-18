"""Regression checks at the real-transport boundary, without robot hardware."""

import sys
import tempfile
import time
import unittest
from pathlib import Path

from journal import Journal
from motion_control import Runner, Step
from project_inputs import enabled_channels, temperatures
from sdk_transport import SDKTransport, bridge_command

MOCK_BRIDGE = r'''
import sys
print("S2 HELLO 1 " + sys.argv[1], flush=True)
velocity = 0
for line in sys.stdin.buffer:
    if line.endswith(b"\r\n"):
        raise ValueError("bridge protocol expects LF")
    command = line.decode("ascii").split()
    if command[0] == "MOVE":
        velocity = float(command[2])
        print("S2 ACK " + command[1] + " 0", flush=True)
        continue
    if command[0] == "STOP":
        velocity = 0
        print("S2 ACK " + command[1] + " 0", flush=True)
        continue
    if command[0] == "PING":
        print("S2 L 67 29 1.2 " + " ".join(f"{i+40} -1.23 0.4 0.2 0" for i in range(12)), flush=True)
        state = [3 if velocity else 1, 1 if velocity else 0, 0, 0.33, 0]
        state += [0, 0, 0.33, velocity, 0, 0]
        state += [0] * 9 + [12, 13, 14, 15]
        print("S2 S " + " ".join(map(str, state)), flush=True)
'''


class SDKTransportTests(unittest.TestCase):
    def start_bridge(self, control):
        transport = SDKTransport([sys.executable, "-u", "-c", MOCK_BRIDGE,
                                  "control" if control else "readonly"], control)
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
