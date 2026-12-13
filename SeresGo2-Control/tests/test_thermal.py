"""Exercise the integrated thermal page without probing the user's hardware."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from qtpy import API_NAME, QtCore, QtTest, QtWidgets

from start import MainWindow

if API_NAME == "PySide6":
    from saidog import HAL_pre203_rtsp as camera
    from saidog import HAL_startup_shutdown as hal
    from saidog import HAL_ut3200_serial as ut


@unittest.skipUnless(API_NAME == "PySide6", "Thermal monitoring requires PySide6")
class ThermalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def wait_for(self, check, timeout=4):
        deadline = monotonic() + timeout
        while not check() and monotonic() < deadline:
            QtTest.QTest.qWait(15)
        self.assertTrue(check())

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.window = MainWindow(Path(temp.name) / "scenarios.json")
        self.window.show()
        self.window.go_to("thermal")
        self.m = self.window.thermal_monitor
        self.addCleanup(self.dispose)
        self.assertIsNotNone(self.m)
        QtTest.QTest.qWait(125)
        self.entered = Event()
        self.release = Event()
        self.addCleanup(self.release.set)
        self.port = Mock()
        self.port.write.side_effect = self.block_write
        self.port.cancel_write.side_effect = self.release.set
        self.m.rtsp_url = "rtsp://localhost/test"
        ports = [SimpleNamespace(device="COM_TEST", description="stub")] * 20
        patches = ExitStack()
        self.addCleanup(patches.close)
        patches.enter_context(patch.object(ut.serial.tools.list_ports, "comports", return_value=ports))
        self.open_port = patches.enter_context(patch.object(ut.serial, "Serial", return_value=self.port))

    def block_write(self, data):
        self.entered.set()
        if not self.release.wait(6):
            raise TimeoutError("test watchdog")
        return len(data)

    def dispose(self):
        self.window.close()
        self.wait_for(lambda: not self.window.isVisible(), 5)
        self.window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

    def test_blocked_write_cancel_other_controls_and_retry(self):
        m = self.m
        m.ut3200_button.click()
        self.wait_for(self.entered.is_set)
        self.assertEqual(self.open_port.call_args.kwargs["write_timeout"], 0.5)
        self.assertTrue(m.owns_input("UT3200"))
        self.assertIn("取消", m.ut3200_button.text())
        self.assertTrue(m.udp_button.isEnabled() and m.IRCam_button.isEnabled())
        m.csv_button.click()
        self.wait_for(lambda: m.csv_button not in m.operations)
        self.assertTrue(m.csv_button.isChecked())
        self.window.go_to("overview")
        self.assertTrue(self.window.emergency_btn.isVisible())
        self.window.go_to("thermal")
        m.csv_button.click()
        m.ut3200_button.click()
        self.wait_for(lambda: not m.operations)
        self.port.cancel_write.assert_called_once()
        self.port.close.assert_called_once()
        self.open_port.assert_called_once()
        self.assertFalse(m.owns_input("UT3200"))
        self.assertFalse(m.ut3200_button.isChecked())
        self.assertIsNone(self.app.activeModalWidget())
        with patch.object(ut.serial.tools.list_ports, "comports", return_value=[]):
            m.ut3200_button.click()
            self.wait_for(lambda: not m.operations)
            self.assertIn("未找到仪器", m.status_log.toPlainText())

    def test_auto_timeout_interrupts_driver(self):
        self.m.CONNECT_TIMEOUT = {"UT3200": 0.35}
        self.m.ut3200_button.click()
        self.wait_for(self.entered.is_set)
        self.wait_for(lambda: not self.m.operations, 2)
        self.assertTrue(self.release.is_set())
        self.assertIn("连接超时", self.m.status_log.toPlainText())
        self.assertTrue(self.m.ut3200_button.isEnabled())
        self.assertFalse(self.m.owns_input("UT3200"))

    def test_continuous_serial_noise_cannot_extend_read_forever(self):
        self.port.read.return_value = b"x"
        with self.assertRaises(TimeoutError):
            ut.HAL_UT3200_ReadResponse(self.port)
        self.assertLessEqual(self.port.read.call_count, 4096)

    def test_close_while_recording_and_scanning(self):
        self.m.csv_button.click()
        self.wait_for(lambda: not self.m.operations)
        self.m.ut3200_button.click()
        self.wait_for(self.entered.is_set)
        self.window.close()
        self.wait_for(lambda: not self.window.isVisible(), 2)
        self.port.close.assert_called_once()
        self.assertFalse(hal.HAL_HasResources())
        self.assertTrue(self.m.shutdown_complete)
        self.assertIsNone(self.m.cleanup.error)

    def test_uncooperative_driver_does_not_block_window_close(self):
        self.port.cancel_write.side_effect = None
        self.m.SHUTDOWN_TIMEOUT = 0.45
        self.m.ut3200_button.click()
        self.wait_for(self.entered.is_set)
        job = self.m.operations[self.m.ut3200_button]
        ticks = []
        timer = QtCore.QTimer(self.window)
        timer.timeout.connect(lambda: ticks.append(monotonic()))
        timer.start(30)
        start = monotonic()
        self.window.close()
        self.assertLess(monotonic() - start, 0.3)
        self.window.close()
        self.wait_for(lambda: not self.window.isVisible(), 1.5)
        self.assertGreater(len(ticks), 3)
        self.assertTrue(job.is_alive())
        self.release.set()
        self.wait_for(lambda: not job.is_alive())
        self.port.close.assert_called_once()
        self.assertFalse(hal.HAL_HasResources())

    def test_cancel_late_camera_and_bound_retries(self):
        cap = Mock()
        cap.isOpened.return_value = True
        cap.read.return_value = (False, None)

        def late_open(url):
            self.entered.set()
            self.release.wait(3)
            return cap

        with patch.object(camera, "HAL_IRCam_Open", side_effect=late_open):
            self.m.IRCam_button.click()
            self.wait_for(self.entered.is_set)
            self.m.IRCam_button.click()
            self.release.set()
            self.wait_for(lambda: not self.m.operations)
            cap.release.assert_called_once()
            cap.read.assert_not_called()
            self.assertTrue(self.m.camera_settings.isEnabled())
        with patch.object(camera, "HAL_IRCam_Open", return_value=cap) as opener, \
                patch.object(camera, "RETRY_DELAYS", (0.03, 0.03, 0.03)):
            self.m.IRCam_button.click()
            self.wait_for(lambda: not self.m.IRCam_button.isChecked() and not self.m.operations)
            self.assertEqual(opener.call_count, 4)
            self.assertIn("重连失败", self.m.status_log.toPlainText())
            self.assertFalse(hal.HAL_HasResources())
