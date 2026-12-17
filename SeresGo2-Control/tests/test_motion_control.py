import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from motion_control import PRESETS, Runner, ScenarioStore, SimulatedTransport, Step


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.transport = SimulatedTransport(feedback=True)
        self.runner = Runner(self.transport)
        self.runner.tick(1.0)

    def test_cycle_completes_only_after_stop_ack(self):
        self.runner.start(replace(PRESETS[-1], repeat=2), 1.0)
        confirmed_modes = []
        previous_phase = self.runner.phase
        for index in range(1, 300):
            now = 1.0 + index / 10
            self.runner.tick(now)
            if self.runner.phase == "running" and previous_phase == "waiting":
                confirmed_modes.append(self.runner.state.mode)
            previous_phase = self.runner.phase
            if self.runner.phase == "stopping":
                break
        self.assertEqual(confirmed_modes, ["stand", "walk", "idle"] * 2)
        self.assertEqual(self.runner.phase, "stopping")
        self.assertTrue(self.runner.stop_unconfirmed)
        self.runner.tick(now + 0.3)
        self.assertEqual(self.runner.phase, "done")
        self.assertFalse(self.runner.stop_unconfirmed)

    def test_stale_or_wrong_ack_cannot_start_a_step(self):
        old_state = self.runner.state
        self.runner.start(PRESETS[0], 1.0)
        ack = self.transport.poll(1.4)
        invalid_samples = (
            replace(ack, sequence=old_state.sequence),
            replace(ack, received_at=1.0),
            replace(ack, applied_command=999),
            replace(ack, mode="idle"),
        )
        for sample in invalid_samples:
            with self.subTest(sample=sample), patch.object(self.transport, "poll", return_value=sample):
                self.runner.tick(1.4)
                self.assertEqual(self.runner.phase, "waiting")
        with patch.object(self.transport, "poll", return_value=ack):
            self.runner.tick(1.4)
        self.assertEqual(self.runner.phase, "running")

    def test_command_timeout_requests_stop(self):
        with patch.object(self.transport, "send"):
            self.runner.start(PRESETS[0], 1.0)
        self.runner.tick(5.1)
        self.assertEqual(self.runner.phase, "stopping")
        self.runner.tick(5.4)
        self.assertEqual(self.runner.phase, "failed")
        self.assertFalse(self.runner.stop_unconfirmed)

    def test_stop_timeout_requires_explicit_retry(self):
        self.runner.start(PRESETS[0], 1.0)
        self.runner.tick(1.4)
        with patch.object(self.transport, "stop"):
            self.runner.cancel(1.4)
        self.runner.tick(5.5)
        self.assertTrue(self.runner.state.stopped)
        self.assertTrue(self.runner.stop_unconfirmed)
        self.assertFalse(self.runner.can_start(5.5))
        self.assertTrue(self.runner.can_stop(5.5))
        self.runner.cancel(5.5)
        self.runner.tick(5.8)
        self.assertEqual(self.runner.phase, "cancelled")
        self.assertFalse(self.runner.stop_unconfirmed)

    def test_continuous_manual_motion_monitors_state_deviation(self):
        self.runner.switch(Step("walk", 0.30, 1), 1.0)
        self.runner.tick(1.4)
        self.runner.tick(3.0)
        self.assertTrue(self.runner.manual_motion)
        invalid = replace(self.transport.poll(3.1), speed=0.8)
        with patch.object(self.transport, "poll", return_value=invalid):
            self.runner.tick(3.1)
        self.assertEqual(self.runner.phase, "stopping")


class ScenarioStoreTests(unittest.TestCase):
    def test_save_replace_failure_preserves_disk_and_memory(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "scenarios.json"
            store = ScenarioStore(path)
            case = PRESETS[-1]
            store.save(case)
            current = path.read_bytes()
            with patch("motion_control.os.replace", side_effect=PermissionError), self.assertRaises(PermissionError):
                store.delete(case.name)
            self.assertEqual(path.read_bytes(), current)
            self.assertEqual(store.items, {case.name: case})
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_rejects_invalid_schema_and_preserves_file(self):
        for source in ('{"version":true,"scenarios":[]}', '{"version":1,"scenarios":{}}', '{invalid'):
            with self.subTest(source=source), TemporaryDirectory() as directory:
                path = Path(directory) / "scenarios.json"
                path.write_text(source, encoding="utf-8")
                with self.assertRaises(ValueError):
                    ScenarioStore(path).load()
                self.assertEqual(path.read_text(encoding="utf-8"), source)
