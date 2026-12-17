"""SD1 UDP transport, with a local socket standing in for the robot."""

import socket
import time
import unittest
from threading import Event, Thread

from math import degrees

from motion_control import Runner, Step
from seres_udp import SeresUdpTransport, command_line, interface_fields


class FakeDog:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.2)
        self.seen = []
        self.action = "stand"
        self.phase = "stopped"
        self.speeds = ("0", "0", "0")
        self.reply = True
        self._stop = Event()
        self._thread = Thread(target=self._run, daemon=True)
        self._thread.start()

    @property
    def port(self):
        return self.sock.getsockname()[1]

    def _run(self):
        while not self._stop.is_set():
            try:
                data, addr = self.sock.recvfrom(2048)
            except TimeoutError:
                continue
            except OSError:
                return
            text = data.decode("utf-8")
            self.seen.append(text)
            parts = text.split(",")
            if len(parts) < 4 or parts[0] != "SD1" or not self.reply:
                continue
            verb, seq = parts[3], parts[2]
            if verb == "ACTION":
                self.action = parts[4]
                self.phase = "executing"
                self.speeds = (parts[5], parts[6], parts[7])
                self.sock.sendto(f"SD1,A,{seq},0,".encode(), addr)
            elif verb == "STOP":
                self.action = "stand"
                self.phase = "stopped"
                self.speeds = ("0", "0", "0")
                self.sock.sendto(f"SD1,A,{seq},0,".encode(), addr)
            if verb in ("PING", "ACTION", "STOP"):
                vx, vy, yaw = self.speeds
                frame = f"SD1,T,8,1000,{self.action},{self.phase},{vx},{vy},{yaw},0,0,0,0"
                self.sock.sendto(frame.encode(), addr)

    def close(self):
        self._stop.set()
        self.sock.close()
        self._thread.join(1)


class SeresUdpTests(unittest.TestCase):
    def setUp(self):
        self.dog = FakeDog()
        self.transport = SeresUdpTransport("127.0.0.1", self.dog.port, 0)
        self.addCleanup(self.transport.close)
        self.addCleanup(self.dog.close)
        self.wait(lambda: self.transport.bound_port)

    def wait(self, ready):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if ready():
                return
            time.sleep(0.02)
        self.fail(f"timed out; packets={self.dog.seen[-4:]}")

    def test_command_line_and_rejected_ports(self):
        self.assertEqual(command_line(21, "STOP"), "SD1,C,21,STOP")
        with self.assertRaises(ValueError):
            SeresUdpTransport("127.0.0.1", 8091, 8080)
        with self.assertRaises(ValueError):
            self.transport.validate_step(Step("walk", 0.2, 2, "turn"))

    def test_walk_and_stop_follow_status_frames(self):
        runner = Runner(self.transport)

        def tick():
            now = time.monotonic()
            runner.tick(now)
            return now

        self.wait(lambda: (tick() or True) and runner.state and runner.state.stopped and not runner.state.fault)
        self.transport.enabled = True
        runner.switch(Step("walk", 0.3, 2), time.monotonic())
        self.wait(lambda: (tick() or True) and runner.phase == "switched")
        self.assertEqual(runner.state.mode, "walk")
        self.assertEqual(runner.state.gait, "straight")
        self.assertFalse(runner.state.stopped)
        action = next(packet for packet in self.dog.seen if ",ACTION," in packet)
        self.assertIn(",cruise,0.3,0,0,0", action)
        runner.cancel(time.monotonic())
        self.wait(lambda: (tick() or True) and runner.phase == "cancelled" and runner.state.stopped)
        self.assertTrue(any(packet.endswith(",STOP") or ",STOP" in packet for packet in self.dog.seen))

    def test_bad_frame_does_not_clear_status(self):
        self.wait(lambda: self.transport.poll(time.monotonic()) and self.transport.poll(time.monotonic()).stopped)
        before = self.transport.poll(time.monotonic()).sequence
        self.dog.sock.sendto(b"not-a-frame", ("127.0.0.1", self.transport.bound_port))
        self.wait(lambda: any(category == "异常" and "丢弃" in detail
                              for category, detail in self.transport.events()))
        state = self.transport.poll(time.monotonic())
        self.assertTrue(state.stopped)
        self.assertGreaterEqual(state.sequence, before)

    def test_link_loss_sends_one_stop(self):
        self.wait(lambda: self.transport.poll(time.monotonic()))
        self.dog.reply = False
        time.sleep(1.15)
        now = time.monotonic()
        state = self.transport.poll(now)
        self.transport.poll(now)
        self.wait(lambda: sum(1 for packet in self.dog.seen if packet.split(",")[3] == "STOP") == 1)
        self.assertEqual(state.fault, "链路中断")
        self.assertFalse(state.stopped)

    def test_status_fields_keep_missing_samples_blank(self):
        self.dog.reply = False
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(sock.close)
        port = self.transport.bound_port
        sock.sendto(b"SD1,T,3,1000,cruise,executing,0.3,,0.1,,0.2,1.5,0", ("127.0.0.1", port))
        sock.sendto(b"SD1,J,4,1000,fl_hip,1.2,36.5,0.4,0.1,-0.2", ("127.0.0.1", port))
        sock.sendto(b"SD1,P,5,1000,48.2,1.1,", ("127.0.0.1", port))
        self.wait(lambda: (fields := interface_fields(self.transport.poll(time.monotonic())))
                  and fields["action"] == "常速直行" and fields["voltage"] == 48.2
                  and "FL_hip_joint" in fields["motors"])
        fields = interface_fields(self.transport.poll(time.monotonic()))
        self.assertEqual(fields["action"], "常速直行")
        self.assertEqual(fields["phase"], "执行中")
        self.assertEqual(fields["vx"], 0.3)
        self.assertIsNone(fields["vy"])
        self.assertIsNone(fields["attitude"][0])
        self.assertAlmostEqual(fields["attitude"][1], degrees(0.2))
        self.assertEqual(fields["voltage"], 48.2)
        self.assertIsNone(fields["soc"])
        self.assertEqual(fields["motors"]["FL_hip_joint"].temperature, 36.5)
        self.assertNotIn("FL_thigh_joint", fields["motors"])
        self.assertIsNone(interface_fields(None))

    def test_shutdown_waits_for_stop_acknowledgement(self):
        self.wait(lambda: self.transport.poll(time.monotonic()))
        self.assertTrue(self.transport.shutdown(1))
        self.assertTrue(self.transport.closed)
