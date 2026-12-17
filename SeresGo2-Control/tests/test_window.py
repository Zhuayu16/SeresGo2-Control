import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from qtpy import QtCore as C
from qtpy import QtGui as G
from qtpy import QtWidgets as W

import start
from motion_control import PRESETS, ScenarioStore, SimulatedTransport


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "scenarios.json"
        self.now = 1.0
        clock = patch("start.monotonic", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.window = self.open_window()

    def open_window(self, legacy=None, feedback=False):
        window = start.MainWindow(self.path, SimulatedTransport(feedback=feedback), legacy=legacy)
        window.session.timer.stop()
        window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose, window)
        return window

    def dispose(self, window):
        window.deleteLater()
        C.QCoreApplication.sendPostedEvents(None, C.QEvent.DeferredDelete)

    def tick(self, elapsed):
        self.now += elapsed
        self.window.session.tick()

    def confirming_window(self):
        self.window = self.open_window(feedback=True)
        return self.window

    def walk(self):
        self.window.navigator["robot"].click()
        self.window.manual.choice_buttons["walk"].click()
        self.window.manual.send.click()
        self.tick(0.4)
        self.assertEqual(self.window.footer_phase.text(), "手动运行中")

    def test_motion_is_not_marked_running_without_feedback(self):
        window = self.window
        window.go_to("robot")
        self.assertFalse(window.manual.send.isEnabled())
        self.assertEqual(window.manual.hint.text(), "没有运动状态反馈，不能把工况标成已运行。")
        window.go_to("tests")
        self.assertFalse(window.tests.run.isEnabled())
        self.assertEqual(window.tests.run_hint.text(), "没有运动状态反馈，不能把工况标成已运行。")
        self.assertEqual(window.footer_phase.text(), "就绪")

    def test_disconnect_during_manual_walk_blocks_motion_until_stop_ack(self):
        self.confirming_window()
        self.walk()
        self.window.session.toggle_simulator()
        self.assertEqual(self.window.footer_phase.text(), "停止未确认")
        with patch("start.ask", return_value=False) as confirm_exit:
            self.assertFalse(self.window.close())
            confirm_exit.assert_called_once()
        self.window.session.toggle_simulator()
        self.assertFalse(self.window.manual.send.isEnabled())
        self.assertFalse(self.window.tests.run.isEnabled())
        self.assertEqual(self.window.stop_btn.text(), "重试停止")
        self.window.stop_btn.click()
        self.assertFalse(self.window.manual.send.isEnabled())
        self.tick(0.3)
        self.assertEqual(self.window.footer_phase.text(), "已停止")
        self.assertTrue(self.window.manual.send.isEnabled())

    def test_close_during_motion_waits_for_confirmed_stop(self):
        self.confirming_window()
        self.walk()
        self.assertFalse(self.window.close())
        self.assertTrue(self.window.isVisible())
        self.tick(0.3)
        self.app.processEvents()
        self.assertFalse(self.window.isVisible())

    def test_timed_manual_turn_stops_after_duration(self):
        self.confirming_window()
        self.window.navigator["robot"].click()
        manual = self.window.manual
        manual.choice_buttons["custom"].click()
        manual.gait.setCurrentIndex(manual.gait.findData("turn"))
        manual.duration.setValue(5)
        manual.send.click()
        self.assertEqual(self.window.session.runner.phase, "waiting")
        self.tick(0.4)
        self.assertEqual(self.window.session.runner.state.gait, "turn")
        self.assertEqual(self.window.session.runner.phase, "running")
        self.tick(4.9)
        self.assertEqual(self.window.session.runner.phase, "running")
        self.tick(0.2)
        self.assertEqual(self.window.session.runner.phase, "stopping")
        self.tick(0.3)
        self.assertEqual(self.window.session.runner.phase, "done")

    def test_default_gaits_are_timed_and_stairs_cannot_send(self):
        self.confirming_window()
        self.window.navigator["robot"].click()
        manual = self.window.manual
        runner = self.window.session.runner
        manual.choice_buttons["stairs"].click()
        self.assertFalse(manual.send.isEnabled())
        self.assertIn("待赛力斯确认", manual.hint.text())
        self.assertEqual(runner.phase, "ready")
        for gait in ("fast", "turn", "in_place"):
            with self.subTest(gait=gait):
                manual.choice_buttons[gait].click()
                self.assertTrue(manual.send.isEnabled())
                self.assertTrue(manual.duration.isEnabled())
                manual.duration.setValue(2)
                manual.send.click()
                self.tick(0.4)
                self.assertEqual(runner.phase, "running")
                self.assertEqual(runner.state.gait, gait)
                if gait == "in_place":
                    self.assertEqual(runner.state.speed, 0)
                self.tick(2.1)
                self.assertEqual(runner.phase, "stopping")
                self.tick(0.3)
                self.assertEqual(runner.phase, "done")

    def test_go2_sdk_action_is_visible_and_has_explicit_parameters(self):
        self.window.go_to("robot")
        manual = self.window.manual
        manual.choice_buttons["euler"].click()
        self.assertTrue(manual.sdk_options.isVisible())
        manual.euler_angles[1].setValue(0.15)
        self.assertEqual(manual._selected_step().sdk_args, (0, 0.15, 0))
        self.assertFalse(manual.send.isEnabled())

    def test_toolbar_opens_the_real_udp_link(self):
        from seres_udp import SeresUdpTransport

        window = self.window
        with patch("diagnostics.warn") as warned:
            window.devices.dog_host.setText("")
            window.connect_btn.click()
            self.assertTrue(warned.called)
        self.assertIsInstance(window.session.transport, start.SimulatedTransport)
        self.assertEqual(window._active_page, "devices")
        window.devices.dog_host.setText("127.0.0.1")
        window.devices.listen_port.setText("0")
        window.connect_btn.click()
        self.app.processEvents()
        transport = window.session.transport
        self.addCleanup(transport.close)
        self.assertIsInstance(transport, SeresUdpTransport)
        self.assertEqual(window.footer_link.text().split("/")[0].strip(), "赛力斯自研机器狗 · UDP")

    def test_temperature_and_status_follow_the_sd1_fields(self):
        window = self.window
        window.go_to("telemetry")
        headers = [window.telemetry.table.horizontalHeaderItem(i).text()
                   for i in range(window.telemetry.table.columnCount())]
        self.assertEqual(headers, ["关节", "温度 °C", "扭矩 N·m", "电流 A", "角度 rad", "角速度 rad/s"])
        self.assertEqual(window.telemetry.table.rowCount(), 8)
        self.assertTrue(all(item == "—" for item in (
            window.telemetry.table.item(0, 1).text(), window.overview.metrics[1].text(),
            window.overview.metrics[2].text(), window.inspector.speed.text(),
        )))
        self.assertEqual(set(window.inspector.signals), {"action", "phase", "velocity", "attitude", "fault"})
        self.assertEqual(window.inspector.signals["action"].text(), "—")
        self.assertEqual(window.manual.robot.motor_overlay.selector.count(), 8)

    def test_case_editor_offers_only_confirmed_sd1_actions(self):
        page = self.window.tests
        names = [page.presets.itemText(i) for i in range(page.presets.count())]
        self.assertIn("直立 → 行走 → 待机", names)
        self.assertFalse(any(name.startswith(("跳跃", "转弯", "静步", "小跑", "节能", "趴下")) for name in names))
        mode = page.table.cellWidget(0, 1)
        gait = page.table.cellWidget(1, 2)
        self.assertEqual([mode.itemData(i) for i in range(mode.count())], ["stand", "walk", "idle"])
        self.assertEqual([mode.itemText(i) for i in range(mode.count())], ["直立保持", "行走", "待机"])
        self.assertEqual(gait.currentData(), "straight")
        self.assertEqual(gait.currentText(), "常速直行")
        self.assertNotIn("turn", [gait.itemData(i) for i in range(gait.count())])

    def test_language_toggle_preserves_command_ids_and_log_filter(self):
        w = self.window
        w.go_to("robot")
        button = w.manual.choice_buttons["damp"]
        self.assertEqual(button.text(), "阻尼")
        self.assertEqual(w.connect_btn.text(), "连接自研机器狗")
        w.language_btn.click()
        self.assertEqual(button.text(), "Damping")
        self.assertEqual(w.connect_btn.text(), "Connect SERES Dog")
        w.go_to("logs")
        w.logs.category.setCurrentIndex(w.logs.category.findText("Execution"))
        self.assertEqual(w.logs._filter()[0], "执行")
        self.assertEqual(w.tests.table.cellWidget(0, 1).currentData(), "stand")
        w.language_btn.click()
        self.assertEqual(button.text(), "阻尼")
        self.assertEqual(w.logs.category.currentText(), "执行")

    def test_execution_records_clear_on_close_without_losing_history(self):
        self.assertEqual(self.window.inspector.log.count(), 0)
        self.window.session.record("执行", "本次会话记录")
        self.assertEqual(self.window.inspector.log.count(), 1)
        journal = self.window.session.journal
        self.assertTrue(self.window.close())
        self.assertEqual(self.window.inspector.log.count(), 0)
        self.assertTrue(journal.query("执行", "本次会话记录"))
        self.assertEqual(self.open_window().inspector.log.count(), 0)

    def test_global_emergency_stop_requires_stop_confirmation_and_reset(self):
        self.confirming_window()
        self.walk()
        runner = self.window.session.runner
        self.window.go_to("logs")
        self.assertTrue(self.window.emergency_btn.isVisible())
        self.window.emergency_btn.click()
        self.assertTrue(runner.emergency_latched)
        self.assertEqual(runner.phase, "stopping")
        self.assertFalse(self.window.reset_stop_btn.isEnabled())
        self.tick(0.3)
        self.assertEqual(runner.phase, "cancelled")
        self.assertFalse(self.window.manual.send.isEnabled())
        self.assertFalse(self.window.tests.run.isEnabled())
        with patch("start.ask", return_value=True):
            self.window.reset_stop_btn.click()
        self.assertFalse(runner.emergency_latched)
        self.assertTrue(self.window.tests.run.isEnabled())

    def test_duplicate_and_run_single_step(self):
        self.confirming_window()
        self.window.go_to("tests")
        page = self.window.tests
        page.table.selectRow(1)
        original = page._values()
        page.duplicate.click()
        self.assertEqual(page._values(), original[:2] + [original[1]] + original[2:])
        self.assertEqual(page.table.currentRow(), 2)
        page.run_step.click()
        self.tick(0.4)
        runner = self.window.session.runner
        self.assertEqual(runner.total, 1)
        self.assertEqual(runner.state.mode, original[1][0])
        self.assertEqual(runner.phase, "running")

    def test_urdf_views_render_and_share_moving_feedback(self):
        self.confirming_window()
        self.walk()
        manual, overview = self.window.manual.robot, self.window.overview.robot
        self.assertIsNotNone(manual.model, manual.toolTip())
        self.assertIs(manual.model, overview.model)
        self.assertIs(manual.state, overview.state)
        self.assertTrue(manual.timer.isActive())
        self.assertFalse(overview.timer.isActive())
        first = manual.grab().toImage()
        self.tick(0.23)
        second = manual.grab().toImage()
        self.assertNotEqual(first, second)
        self.window.navigator["overview"].click()
        self.assertTrue(overview.timer.isActive())
        self.assertFalse(manual.timer.isActive())
        self.window.session.toggle_simulator()
        self.assertIsNone(overview.state)
        self.assertEqual(overview.last_state.mode, "walk")
        self.assertFalse(overview.timer.isActive())

    def test_mouse_orbit_roll_zoom_and_reset(self):
        view = self.window.overview.robot
        original = (view.azimuth, view.elevation, view.roll, view.zoom)

        def mouse(event_type, x, y, button, buttons):
            position = C.QPointF(x, y)
            screen = C.QPointF(view.mapToGlobal(position.toPoint()))
            event = G.QMouseEvent(event_type, position, screen, button, buttons, C.Qt.NoModifier)
            self.app.sendEvent(view, event)

        for button in (C.Qt.LeftButton, C.Qt.RightButton):
            mouse(C.QEvent.MouseButtonPress, 200, 125, button, button)
            mouse(C.QEvent.MouseMove, 260, 160, C.Qt.NoButton, button)
            mouse(C.QEvent.MouseButtonRelease, 260, 160, button, C.Qt.NoButton)
        self.assertNotEqual((view.azimuth, view.elevation), original[:2])
        self.assertNotEqual(view.roll, original[2])

        position = C.QPointF(200, 125)
        screen = C.QPointF(view.mapToGlobal(position.toPoint()))
        wheel = G.QWheelEvent(position, screen, C.QPoint(), C.QPoint(0, 120), C.Qt.NoButton,
                              C.Qt.NoModifier, C.Qt.NoScrollPhase, False)
        self.app.sendEvent(view, wheel)
        self.assertGreater(view.zoom, original[3])
        mouse(C.QEvent.MouseButtonDblClick, 200, 125, C.Qt.LeftButton, C.Qt.LeftButton)
        self.assertEqual((view.azimuth, view.elevation, view.roll, view.zoom), original)

    def test_preset_edit_save_reload_and_delete(self):
        self.window.navigator["tests"].click()
        page = self.window.tests
        page.name.clear()
        self.assertFalse(page.save.isEnabled())
        self.assertFalse(page.run.isEnabled())
        page.name.setText("回归用例")
        page.repeat.setValue(2)
        page.table.selectRow(0)
        page.down.click()
        page.save.click()
        self.assertTrue(self.path.is_file())

        reopened = self.open_window().tests
        reopened.load_saved.click()
        self.assertEqual(reopened.name.text(), "回归用例")
        self.assertEqual(reopened.repeat.value(), 2)
        self.assertEqual(reopened.table.cellWidget(0, 1).currentData(), "walk")
        with patch("pages.ask", return_value=True):
            reopened.delete_saved.click()
        self.assertEqual(self.open_window().tests.saved.count(), 0)

    def test_invalid_file_disables_writes(self):
        self.path.write_text("{broken", encoding="utf-8")
        page = self.open_window().tests
        self.assertTrue(page.store_error)
        self.assertFalse(page.save.isEnabled())
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{broken")

    def test_saving_legacy_case_migrates_to_current_path(self):
        legacy = self.path.with_name("legacy.json")
        ScenarioStore(legacy).save(PRESETS[0])
        original = legacy.read_bytes()
        page = self.open_window(legacy=legacy).tests
        page.load_saved.click()
        page.name.setText("旧用例迁移")
        page.save.click()
        self.assertEqual(legacy.read_bytes(), original)
        self.assertEqual(self.open_window().tests.saved.currentText(), "旧用例迁移")

    def test_theme_and_layout_scale_round_trip(self):
        self.window.resize(1430, 880)
        self.app.processEvents()
        self.assertEqual(self.window._ui_scale, 1)
        row_height = self.window.tests.table.rowHeight(0)
        self.window.theme_button.click()
        self.assertEqual(self.window._theme_name, "light")
        self.window.resize(2145, 1320)
        self.app.processEvents()
        fit = min(self.window.width() / 1430, self.window.height() / 880)
        expected_scale = max(1, round(fit * 20) / 20)
        self.assertEqual(self.window._ui_scale, expected_scale)
        self.assertEqual(self.window.tests.table.rowHeight(0), round(row_height * expected_scale))
        self.window.resize(1430, 880)
        self.app.processEvents()
        self.assertEqual(self.window._ui_scale, 1)
        self.assertEqual(self.window.tests.table.rowHeight(0), row_height)
