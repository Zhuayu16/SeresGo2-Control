"""Overview, manual control and automated test editor."""

from qtpy import QtCore as C
from qtpy import QtWidgets as W

from appearance import PanelSplit, action, card, controls, line, text
from graphics import RobotView, SpeedPlot
from motion_control import GAITS, MAX_DEMO_SPEED, MODES, PRESETS, Scenario, Step
from sdk_transport import MAX_GO2_SPEED, SDKTransport


def heading(title, subtitle):
    layout = W.QVBoxLayout()
    layout.setSpacing(4)
    layout.addWidget(text(title, "title"))
    layout.addWidget(text(subtitle, "muted"))
    return layout


def combo(options):
    result = W.QComboBox()
    for key, title in options.items():
        result.addItem(title, key)
    return result


def integer(low, high, value, suffix=""):
    result = W.QSpinBox()
    result.setRange(low, high)
    result.setValue(value)
    result.setSuffix(suffix)
    return result


def speed_box(value):
    result = W.QDoubleSpinBox()
    result.setRange(0.01, MAX_DEMO_SPEED)
    result.setDecimals(2)
    result.setSingleStep(0.05)
    result.setValue(value)
    return result


def ask(parent, title, message):
    return W.QMessageBox.question(
        parent, title, message, W.QMessageBox.Yes | W.QMessageBox.No, W.QMessageBox.No,
    ) == W.QMessageBox.Yes


def warn(parent, title, message):
    dialog = W.QMessageBox(W.QMessageBox.Warning, title, message, parent=parent)
    dialog.setTextFormat(C.Qt.PlainText)
    dialog.exec_()


class Overview(W.QWidget):
    def __init__(self, go_to):
        super().__init__()
        root = W.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        root.addLayout(heading("设备总览", "查看 Go2 的连接状态、姿态和关键读数。"))
        summary = W.QHBoxLayout()
        self.metrics = []
        for title in ("数据源", "地面速度", "最高电机温度", "电池电量"):
            panel, body = card("inset", spacing=4, margins=(10, 7, 10, 7))
            body.addWidget(text(title, "small"))
            value = text("—", "value")
            body.addWidget(value)
            summary.addWidget(panel, 1)
            self.metrics.append(value)
        root.addLayout(summary)

        viewport, layout = card(spacing=9)
        self.robot = RobotView()
        self.robot.setMinimumHeight(232)
        perspective = action("透视", lambda: self.robot.set_side_view(False), "seg")
        side = action("侧视", lambda: self.robot.set_side_view(True), "seg")
        self.view_buttons = W.QButtonGroup(self)
        for button in (perspective, side):
            button.setCheckable(True)
            self.view_buttons.addButton(button)
        perspective.setChecked(True)
        layout.addLayout(controls(text("机器狗姿态", "section"), None, perspective, side))
        layout.addWidget(self.robot, 1)
        self.view_status = text("等待设备反馈", "muted")
        layout.addLayout(controls(self.view_status, None, text("位置单位 m  ·  姿态单位 °", "small")))

        trace, layout = card(spacing=7)
        self.plot = SpeedPlot()
        layout.addLayout(controls(text("速度趋势", "section"), None, text("m/s  ·  最近 30 s", "small")))
        layout.addWidget(self.plot, 1)
        self.panels = PanelSplit(
            C.Qt.Vertical, lambda height: round(height * 0.60),
            "调整姿态与速度趋势高度",
        )
        self.panels.addWidget(viewport)
        self.panels.addWidget(trace)
        root.addWidget(self.panels, 1)
        root.addLayout(controls(
            None, action("进入机器狗控制", lambda: go_to("robot")),
            action("打开测试管理", lambda: go_to("tests"), "primary"),
        ))

    def update_device(self, state, samples, now, transport=None):
        real = isinstance(transport, SDKTransport)
        battery, motors = transport.low_snapshot(now) if real else ((None,), state.motors if state else ())
        soc = battery[0]
        temperatures = [motor.temperature for motor in motors if motor.temperature is not None]
        for label, value in zip(self.metrics, (
            "SDK2 真机" if real else "模拟数据", f"{state.speed:.2f} m/s" if state else "—",
            f"{max(temperatures):.1f} °C" if temperatures else "—", f"{soc:.0f}%" if soc is not None else "—",
        )):
            label.setText(value)
        self.plot.set_samples(samples, now)
        if state:
            self.view_status.setText(f"{MODES.get(state.mode, state.mode)}   /   {state.motion}")
        else:
            self.view_status.setText("设备反馈中断")

    def apply_colors(self, colors):
        self.robot.set_colors(colors)
        self.plot.colors = colors
        self.plot.update()


class ManualPage(W.QWidget):
    def __init__(self, session, go_to):
        super().__init__()
        self.session = session
        self.choices = W.QButtonGroup(self)
        self.choice_buttons = {}
        self._manual_ready = None
        root = W.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(13)
        root.addLayout(heading("机器狗控制", "选择目标工况，发送指令后在右侧查看设备确认。"))
        box, layout = card(margins=(15, 13, 15, 14))
        layout.addWidget(text("目标工况", "section"))
        modes = W.QGridLayout()
        modes.setSpacing(8)
        for index, (key, title, detail) in enumerate((
            ("stand", "直立", "保持站立 · 静态功耗与姿态保持"),
            ("walk", "行走", "连续行走 · 动态能耗与运行稳定性"),
            ("idle", "待机", "静止待命 · 功耗与温升基线"),
            ("custom", "自定义测试", "指定步态、速度和持续时间"),
        )):
            button = action(f"{title}\n{detail}", role="mode")
            button.setCheckable(True)
            button.setMinimumHeight(64)
            button.clicked.connect(self._selection_changed)
            self.choices.addButton(button)
            self.choice_buttons[key] = button
            modes.addWidget(button, index // 2, index % 2)
        layout.addLayout(modes)
        root.addWidget(box)

        self.custom, layout = card(margins=(15, 13, 15, 14))
        layout.addWidget(text("自定义测试参数", "section"))
        form = W.QGridLayout()
        form.setSpacing(8)
        self.gait = combo(GAITS)
        self.speed = speed_box(0.4)
        self.speed.setMinimum(0.05)
        self.speed.setSuffix(" m/s")
        self.duration = integer(5, 600, 30, " s")
        for col, (title, field) in enumerate((
            ("步态", self.gait), ("目标速度", self.speed), ("持续时间", self.duration),
        )):
            form.addWidget(text(title, "muted"), 0, col)
            form.addWidget(field, 1, col)
            form.setColumnStretch(col, 1)
            field.setAccessibleName(title)
        layout.addLayout(form)
        root.addWidget(self.custom)

        command, layout = card(margins=(15, 13, 15, 14))
        layout.addWidget(text("工况执行", "section"))
        self.hint = text("", "muted")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.send = action("发送指令", self._send, "primary")
        layout.addLayout(controls(action("编排多步骤用例", lambda: go_to("tests")), None, self.send))
        root.addWidget(command)
        pose, layout = card()
        layout.addWidget(text("姿态响应", "section"))
        self.robot = RobotView()
        self.robot.setMinimumHeight(168)
        self.robot.set_side_view(True)
        layout.addWidget(self.robot, 1)
        root.addWidget(pose, 1)
        self.choice_buttons["stand"].setChecked(True)
        self._selection_changed()

    def _selected(self):
        return next(key for key, button in self.choice_buttons.items() if button.isChecked())

    def _selection_changed(self):
        custom = self._selected() == "custom"
        self.custom.setVisible(custom)
        self.refresh()

    def _send(self):
        mode = self._selected()
        try:
            if mode == "custom":
                step = Step("walk", self.speed.value(), self.duration.value(), self.gait.currentData())
                case = Scenario(f"自定义 · {GAITS[step.gait]}", (step,))
                self.session.start_case(case)
            else:
                self.session.switch_mode(Step(mode, 0.30 if mode == "walk" else 0, 1))
        except ValueError as exc:
            warn(self, "指令未发送", str(exc))

    def refresh(self):
        runner = self.session.runner
        active = runner.active
        real = isinstance(self.session.transport, SDKTransport)
        key = (active, real)
        if self._manual_ready != key:
            self._manual_ready = key
            for mode, button in self.choice_buttons.items():
                button.setEnabled(not active and (not real or mode != "idle"))
            self.speed.setMaximum(MAX_GO2_SPEED if real else MAX_DEMO_SPEED)
            if real:
                self.gait.setCurrentIndex(0)
                if self.choice_buttons["idle"].isChecked():
                    self.choice_buttons["stand"].setChecked(True)
            self.gait.setEnabled(not real)
            self.custom.setEnabled(not active)
        if runner.stop_unconfirmed and not active:
            self.send.setEnabled(False)
            self.hint.setText("停止状态未确认。设备在线后可点击「重试停止」。")
            return
        if real and not self.session.transport.enabled:
            self.send.setEnabled(False)
            self.hint.setText("在「设备连接」中确认双路 DDS 反馈并授权运动控制。")
            return
        if self._selected() == "custom":
            ready = self.session.can_start()
            self.send.setEnabled(ready)
            self.hint.setText(
                "限时运行，时间结束后等待设备确认停止。" if ready or active
                else "设备静止且反馈正常后，可以开始限时测试。"
            )
        else:
            self.send.setEnabled(self.session.can_switch())
            self.hint.setText("收到状态反馈后确认切换。使用上方「停止运行」结束行走。")


class TestsPage(W.QWidget):
    def __init__(self, session, store, store_error=""):
        super().__init__()
        self.session = session
        self.store = store
        self.store_error = store_error
        self.saved_name = None
        self.baseline = None
        self._locked = None
        self._ui_scale = 1
        root = W.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        root.addLayout(heading("测试管理", "编排测试步骤、保存典型用例，并根据设备反馈自动执行。"))

        library, layout = card()
        self.presets = combo({i: case.name for i, case in enumerate(PRESETS)})
        self.presets.setAccessibleName("预设工况")
        self.load_preset = action("载入预设", self._open_preset)
        self.new = action("新建", self._new_case)
        layout.addLayout(controls(
            text("测试用例", "section"), None, self.presets, self.load_preset, self.new,
        ))
        self.saved = W.QComboBox()
        self.saved.setMinimumWidth(134)
        self.saved.setAccessibleName("已保存用例")
        self.load_saved = action("打开", self._open_saved)
        self.delete_saved = action("删除", self._delete, "stop")
        layout.addLayout(controls(text("已保存用例", "muted"), self.saved,
                                  self.load_saved, self.delete_saved, None))
        self.saved.currentIndexChanged.connect(lambda: self.refresh())
        if store_error:
            warning = text(store_error, "bad")
            warning.setWordWrap(True)
            layout.addWidget(warning)
        root.addWidget(library)

        editor, layout = card()
        self.name = W.QLineEdit()
        self.name.setMaxLength(60)
        self.name.setPlaceholderText("输入用例名称")
        self.name.setAccessibleName("用例名称")
        self.name.textChanged.connect(self.refresh)
        self.repeat = integer(1, 20, 1, " 次")
        self.repeat.setAccessibleName("循环次数")
        form = W.QHBoxLayout()
        form.setSpacing(7)
        form.addWidget(text("用例名称", "muted"))
        form.addWidget(self.name, 1)
        form.addWidget(text("循环次数", "muted"))
        form.addWidget(self.repeat)
        layout.addLayout(form)
        self.table = W.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(("步骤", "运动模式", "步态", "速度 (m/s)", "持续 (s)"))
        self.table.verticalHeader().hide()
        # Row heights follow the window scale. Qt's font-based minimum can retain the larger height on restore.
        self.table.verticalHeader().setMinimumSectionSize(1)
        self.table.setMinimumHeight(172)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setAccessibleName("工况步骤")
        sizes = self.table.horizontalHeader()
        sizes.setSectionResizeMode(W.QHeaderView.Stretch)
        sizes.setSectionResizeMode(0, W.QHeaderView.Fixed)
        sizes.resizeSection(0, 54)
        layout.addWidget(self.table, 1)
        self.table.currentCellChanged.connect(lambda: self.refresh())
        self.add = action("添加步骤", self._add)
        self.up = action("↑ 上移", lambda: self._move(-1))
        self.down = action("↓ 下移", lambda: self._move(1))
        self.remove = action("删除步骤", self._remove)
        self.save = action("保存用例", self._save)
        layout.addLayout(controls(self.add, self.up, self.down, self.remove, None, self.save))
        layout.addWidget(line())
        self.run_hint = text("", "muted")
        self.run_hint.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.run = action("运行用例", self._run, "primary")
        run_row = W.QHBoxLayout()
        run_row.addWidget(self.run_hint, 1)
        run_row.addWidget(self.run)
        layout.addLayout(run_row)
        root.addWidget(editor, 1)
        self.presets.setCurrentIndex(len(PRESETS) - 1)
        self._reload_saved()
        self._load(PRESETS[-1])

    def _values(self):
        result = []
        for row in range(self.table.rowCount()):
            mode, gait, speed, duration = (self.table.cellWidget(row, i) for i in range(1, 5))
            key = mode.currentData()
            result.append((key, speed.value() if key == "walk" else 0.0,
                           duration.value(), gait.currentData() if key == "walk" else "straight"))
        return result

    def _snapshot(self):
        return self.name.text().strip(), tuple(self._values()), self.repeat.value()

    def _scenario(self):
        name, rows, repeat = self._snapshot()
        return Scenario(name, tuple(Step(*row) for row in rows), repeat)

    def can_discard(self):
        return self._snapshot() == self.baseline or ask(
            self, "用例有未保存的修改", "放弃当前用例的修改？",
        )

    def _set_rows(self, rows, selected=0):
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(0)
            for i, (key, speed, duration, gait) in enumerate(rows):
                self.table.insertRow(i)
                self.table.setRowHeight(i, round(36 * self._ui_scale))
                index = W.QTableWidgetItem(str(i + 1))
                index.setTextAlignment(C.Qt.AlignCenter)
                self.table.setItem(i, 0, index)
                mode, gait_field = combo(MODES), combo({None: "—", **GAITS})
                gait_field.model().item(0).setEnabled(False)
                mode.setCurrentIndex(mode.findData(key))
                gait_field.setCurrentIndex(gait_field.findData(gait) if key == "walk" else 0)
                rate = speed_box(speed)
                self._mode_changed(mode, gait_field, rate)
                mode.currentIndexChanged.connect(
                    lambda _, field=mode, ga=gait_field, sp=rate: self._mode_changed(field, ga, sp)
                )
                for col, (title, widget) in enumerate((
                    ("运动模式", mode), ("步态", gait_field), ("速度", rate),
                    ("持续时间", integer(1, 600, duration)),
                ), 1):
                    widget.setAccessibleName(f"第 {i + 1} 步{title}")
                    self.table.setCellWidget(i, col, widget)
                self.table.item(i, 0).setToolTip("选中步骤后可上移、下移或删除")
            if rows:
                self.table.selectRow(max(0, min(selected, len(rows) - 1)))
        finally:
            self.table.blockSignals(False)
        self.refresh()

    def set_ui_scale(self, factor):
        self._ui_scale = factor
        self.table.horizontalHeader().resizeSection(0, round(54 * factor))
        for index in range(self.table.rowCount()):
            self.table.setRowHeight(index, round(36 * factor))

    def _mode_changed(self, mode, gait, speed):
        walking = mode.currentData() == "walk"
        gait.setEnabled(walking)
        speed.setEnabled(walking)
        if walking:
            if not gait.currentData():
                gait.setCurrentIndex(1)
            if speed.value() <= 0:
                speed.setValue(0.30)
            speed.setMinimum(0.01)
            speed.setSpecialValueText("")
        else:
            gait.setCurrentIndex(0)
            speed.setMinimum(0)
            speed.setValue(0)
            speed.setSpecialValueText("—")

    def _load(self, case, saved=False):
        self.saved_name = case.name if saved else None
        self.name.setText(case.name)
        self.repeat.setValue(case.repeat)
        self._set_rows([(s.mode, s.speed, s.duration, s.gait) for s in case.steps])
        self.baseline = self._snapshot()

    def _reload_saved(self, select=None):
        self.saved.blockSignals(True)
        self.saved.clear()
        self.saved.addItems(sorted(self.store.items))
        if select is not None:
            self.saved.setCurrentText(select)
        self.saved.blockSignals(False)
        self.refresh()

    def _open_preset(self):
        if self.can_discard():
            self._load(PRESETS[self.presets.currentData()])

    def _open_saved(self):
        name = self.saved.currentText()
        if name and self.can_discard():
            self._load(self.store.items[name], saved=True)

    def _new_case(self):
        if self.can_discard():
            self._load(Scenario("新用例", (Step("stand", 0, 3),)))
            self.name.selectAll()
            self.name.setFocus()

    def _add(self):
        rows = self._values()
        self._set_rows(rows + [("stand", 0, 3, "straight")], len(rows))
        self.table.scrollToBottom()

    def _move(self, offset):
        row = self.table.currentRow()
        dest = row + offset
        rows = self._values()
        if 0 <= row < len(rows) and 0 <= dest < len(rows):
            rows[row], rows[dest] = rows[dest], rows[row]
            self._set_rows(rows, dest)

    def _remove(self):
        row = self.table.currentRow()
        rows = self._values()
        if row >= 0:
            rows.pop(row)
            self._set_rows(rows, row)

    def _save(self):
        try:
            case = self._scenario()
            self.store.save(case, self.saved_name)
        except (ValueError, OSError) as exc:
            warn(self, "保存失败", str(exc))
            return
        self.saved_name = case.name
        self.baseline = self._snapshot()
        self._reload_saved(case.name)
        self.session.record("用例", f"已保存「{case.name}」")

    def _delete(self):
        name = self.saved.currentText()
        if not name or not ask(self, "删除用例", f"删除已保存用例「{name}」？"):
            return
        try:
            self.store.delete(name)
        except OSError as exc:
            warn(self, "删除失败", str(exc))
            return
        if name == self.saved_name:
            self.saved_name = None
        self._reload_saved()
        self.session.record("用例", f"已删除「{name}」")

    def _run(self):
        try:
            self.session.start_case(self._scenario())
        except ValueError as exc:
            warn(self, "无法运行用例", str(exc))

    def refresh(self):
        if not hasattr(self, "run"):
            return
        runner = self.session.runner
        active = runner.active
        if self._locked != active:
            self._locked = active
            for widget in (self.presets, self.saved, self.name, self.repeat, self.table,
                           self.load_preset, self.new):
                widget.setEnabled(not active)
        count = self.table.rowCount()
        row = self.table.currentRow()
        self.load_saved.setEnabled(not active and self.saved.count() > 0)
        self.delete_saved.setEnabled(not active and self.saved.count() > 0 and not self.store_error)
        self.add.setEnabled(not active and count < 30)
        self.remove.setEnabled(not active and row >= 0 and count > 1)
        self.up.setEnabled(not active and row > 0)
        self.down.setEnabled(not active and 0 <= row < count - 1)
        name_ready = bool(self.name.text().strip())
        self.save.setEnabled(not active and name_ready and not self.store_error)
        ready = name_ready and self.session.can_start()
        self.run.setEnabled(ready)
        if active:
            hint = "执行中"
        elif runner.stop_unconfirmed:
            hint = "停止状态未确认"
        elif not name_ready:
            hint = "请输入用例名称"
        elif ready:
            hint = "可运行当前用例"
        else:
            hint = "等待设备静止且反馈正常"
        self.run_hint.setText(hint)
