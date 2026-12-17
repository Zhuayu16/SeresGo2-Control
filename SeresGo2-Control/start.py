"""Desktop entry point for the SERES Go2 control application."""

import sqlite3
import sys
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from qtpy import API_NAME
from qtpy import QtCore as C
from qtpy import QtGui as G
from qtpy import QtWidgets as W

from appearance import (
    PALETTES,
    LayoutScale,
    PanelSplit,
    action,
    card,
    controls,
    icon,
    line,
    recolor,
    text,
    theme,
)
from diagnostics import DevicesPage, TelemetryPage
from journal import Journal, LogPage
from localization import display, translate_widgets
from motion_control import Runner, ScenarioStore, SimulatedTransport
from pages import ManualPage, Overview, TestsPage, ask, warn
from sdk_transport import SDKTransport
from seres_udp import SeresUdpTransport, interface_fields

PAGES = {
    "overview": "设备总览", "telemetry": "实时遥测", "robot": "机器狗控制",
    "tests": "测试管理", "devices": "设备连接", "logs": "运行日志",
    "thermal": "热管理监控",
}
ROBOT_PAGES = {"robot": "运动控制", **{key: PAGES[key] for key in ("tests", "devices", "logs")}}
PHASES = {
    "ready": "就绪", "waiting": "等待工况反馈", "running": "用例执行中", "stopping": "等待停止反馈",
    "switched": "工况已确认", "done": "用例已完成", "cancelled": "已停止", "failed": "执行异常",
    "accepted": "SDK 已应答", "observing": "等待现场确认",
}


def phase_label(runner):
    if runner.phase == "observing":
        return PHASES["observing"]
    if runner.manual_motion:
        return "手动运行中"
    if runner.phase == "failed" and runner.stop_unconfirmed:
        return "停止未确认"
    return PHASES[runner.phase]


class ControlSession(C.QObject):
    updated = C.Signal()
    event_added = C.Signal(str, str, str)

    def __init__(self, transport, parent=None, journal=None):
        super().__init__(parent)
        self.transport = transport
        self.runner = Runner(transport)
        self.journal = journal
        self.journal_error = ""
        self._link_status = None
        self.now = monotonic()
        self.samples = deque(maxlen=156)
        self.next_sample = self.now
        self.timer = C.QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)

    @property
    def state(self):
        state = self.runner.state
        return state if state is not None and 0 <= self.now - state.received_at <= Runner.SIGNAL_TIMEOUT else None

    def can_start(self):
        return self.runner.can_start(self.now)

    def can_switch(self):
        return self.runner.can_switch(self.now)

    def tick(self):
        self.now = monotonic()
        self.runner.tick(self.now)
        state = self.state
        if isinstance(self.transport, SDKTransport):
            low = bool(self.transport.low_snapshot(self.now)[1])
            status = (state is not None, low, state.fault if state else "")
            if status != self._link_status:
                self._link_status = status
                fault = f"，{status[2]}" if status[2] else ""
                self.record("异常" if fault else "通信",
                            f"运动 DDS {'在线' if state else '离线'} · 低层 DDS {'在线' if low else '离线'}{fault}")
        elif isinstance(self.transport, SeresUdpTransport):
            linked = self.transport.linked(self.now)
            fault = state.fault if state else ""
            status = (linked, self.transport.closed, fault)
            if status != self._link_status:
                self._link_status = status
                if self.transport.closed:
                    text = "自研机器狗 UDP 已断开"
                elif fault:
                    text = f"SD1 周期帧{'在线' if linked else '中断'}，{fault}"
                elif linked:
                    text = "SD1 周期帧在线"
                else:
                    text = "正在等待 SD1 周期帧"
                self.record("异常" if fault or self.transport.closed else "通信", text)
        events = getattr(self.transport, "events", None)
        if events is not None:
            for category, detail in events():
                self.record(category, detail)
        if self.now >= self.next_sample:
            fields = interface_fields(state)
            self.samples.append((self.now, None if fields is None else fields["vx"]))
            self.next_sample = self.now + 0.19
        for category, detail in self.runner.events:
            self.record(category, detail)
        self.runner.events.clear()
        self.updated.emit()

    def switch_mode(self, step):
        self.runner.switch(step, monotonic())
        self.tick()

    def start_case(self, case):
        self.runner.start(case, monotonic())
        self.tick()

    def stop(self):
        self.runner.cancel(monotonic())
        self.tick()

    def emergency_stop(self):
        self.runner.emergency_stop(monotonic())
        self.tick()

    def reset_emergency(self):
        self.runner.reset_emergency(monotonic())
        self.tick()

    def select_sdk(self, argv, control):
        self._check_switch(argv if control else None)
        self.select_transport(SDKTransport(argv, control))

    def _switch_token(self, transport):
        if isinstance(transport, SDKTransport) and transport.control:
            return transport.argv
        if isinstance(transport, SeresUdpTransport):
            return transport.endpoint
        return None

    def _check_switch(self, token=None):
        runner = self.runner
        if runner.active or runner.manual_motion:
            raise ValueError("请先停止当前运行。")
        if runner.stop_unconfirmed:
            if token != self._switch_token(self.transport):
                raise ValueError("停止状态未确认。请使用相同的控制连接重连后重试停止。")
        elif self.state and not self.state.stopped and getattr(self.transport, "enabled", True):
            raise ValueError("请先停止当前设备。")

    def select_transport(self, transport):
        try:
            self._check_switch(self._switch_token(transport))
        except ValueError:
            if isinstance(transport, (SDKTransport, SeresUdpTransport)):
                transport.close()
            raise
        if isinstance(self.transport, (SDKTransport, SeresUdpTransport)):
            self.transport.shutdown()
        self.transport = transport
        if self.runner.stop_unconfirmed:
            self.runner.transport = transport
            self.runner.state = None
        else:
            latched = self.runner.emergency_latched
            self.runner = Runner(transport)
            self.runner.emergency_latched = latched
        self.samples.clear()
        self._link_status = None
        self.record("通信", f"切换数据源 · {transport.label}")
        self.tick()

    def toggle_simulator(self):
        self.transport.connected = not self.transport.connected
        self.record("通信", "模拟设备已连接" if self.transport.connected else "模拟设备已断开")
        self.tick()

    def record(self, category, detail, source=None):
        stamp = datetime.now(timezone.utc).astimezone()
        if self.journal is not None and not self.journal_error:
            try:
                self.journal.append(stamp.isoformat(timespec="milliseconds"), source or self.transport.label, category, detail)
            except sqlite3.Error as exc:
                self.journal_error = f"日志写入失败：{exc}"
                self.event_added.emit(stamp.strftime("%H:%M:%S"), "异常", self.journal_error)
        self.event_added.emit(stamp.strftime("%H:%M:%S"), category, detail)


class Inspector(W.QWidget):
    def __init__(self):
        super().__init__()
        self._ui_scale = 1
        self.setMinimumWidth(282)
        self.setMaximumWidth(650)
        root = W.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(11)

        status, layout = card()
        status.setObjectName("deviceFeedback")
        self.badge = text("等待反馈", "bad")
        layout.addLayout(controls(text("设备反馈", "section"), None, self.badge))
        self.speed = text("—", "readout")
        layout.addWidget(text("纵向速度  m/s", "small"))
        layout.addWidget(self.speed)
        layout.addWidget(line())
        grid = W.QGridLayout()
        grid.setHorizontalSpacing(11)
        grid.setVerticalSpacing(6)
        self.signals = {}
        for i, (key, name) in enumerate((("action", "动作"), ("phase", "阶段"),
                                         ("velocity", "速度 vx / vy / vyaw"), ("attitude", "姿态 R/P/Y · °"),
                                         ("fault", "故障"))):
            grid.addWidget(text(name, "muted"), i, 0)
            readout = text("—")
            readout.setAlignment(C.Qt.AlignRight | C.Qt.AlignVCenter)
            self.signals[key] = readout
            grid.addWidget(readout, i, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        root.addWidget(status)

        execution, layout = card()
        layout.addWidget(text("运行状态", "section"))
        self.phase = text("就绪", "accent")
        self.stage = text("尚未运行用例", "small")
        layout.addLayout(controls(self.phase, None, self.stage))
        self.progress = W.QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(7)
        self.progress.setAccessibleName("用例执行进度")
        layout.addWidget(self.progress)
        self.message = text("等待指令", "muted")
        self.message.setWordWrap(True)
        self.message.setMinimumHeight(32)
        self.message.setMaximumHeight(49)
        layout.addWidget(self.message)
        root.addWidget(execution)

        log, layout = card()
        self.log = W.QListWidget()
        self.log.setMinimumHeight(110)
        self.log.setWordWrap(True)
        self.log.setAccessibleName("操作与设备反馈记录")
        layout.addLayout(controls(text("执行记录", "section")))
        layout.addWidget(self.log, 1)
        root.addWidget(log, 1)

    def record(self, stamp, category, detail):
        if category == "系统":
            return
        if self.log.count() >= 250:
            self.log.takeItem(0)
        item = W.QListWidgetItem()
        item.setData(C.Qt.AccessibleTextRole, f"{stamp} {category} {detail}")
        item.setToolTip(detail)
        entry, layout = card("record", spacing=2, margins=(8, 6, 8, 6))
        layout.addWidget(text(f"{stamp}   {category}", "small"))
        message = text(detail)
        message.setWordWrap(True)
        layout.addWidget(message)
        entry.setAttribute(C.Qt.WA_TransparentForMouseEvents)
        self.log.addItem(item)
        self.log.setItemWidget(item, entry)
        self._fit_record(item, entry)
        self.log.scrollToBottom()

    def _fit_record(self, item, entry):
        layout = entry.layout()
        factor = self._ui_scale
        layout.setContentsMargins(round(8 * factor), round(6 * factor), round(8 * factor), round(6 * factor))
        layout.setSpacing(round(2 * factor))
        height = layout.totalHeightForWidth(max(1, self.log.viewport().width() - round(8 * factor)))
        item.setSizeHint(C.QSize(0, max(round(48 * factor), height)))

    def _fit_records(self):
        for index in range(self.log.count()):
            item = self.log.item(index)
            self._fit_record(item, self.log.itemWidget(item))

    def set_ui_scale(self, factor):
        self._ui_scale = factor
        self._fit_records()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self._fit_records()

    def update_device(self, state, runner, now):
        fields = interface_fields(state)
        ok = fields is not None and not fields["fault"]
        self.badge.setText("反馈正常" if ok else "设备故障" if fields else "等待周期帧")
        recolor(self.badge, "good" if ok else "bad")
        if fields is None:
            values = dict.fromkeys(self.signals, "—")
            self.speed.setText("—")
        else:
            velocity = (fields["vx"], fields["vy"], fields["vyaw"])
            values = {
                "action": fields["action"] or "—",
                "phase": fields["phase"] or "—",
                "velocity": " / ".join("—" if value is None else f"{value:.2f}" for value in velocity),
                "attitude": " / ".join("—" if value is None else f"{value:.1f}" for value in fields["attitude"]),
                "fault": fields["fault"] or "—",
            }
            self.speed.setText("—" if fields["vx"] is None else f"{fields['vx']:.2f}")
        for key, field in self.signals.items():
            field.setText(values[key])
        self.phase.setText(phase_label(runner))
        self.stage.setText(f"{runner.completed} / {runner.total} 步" if runner.total else "尚未运行")
        self.progress.setRange(0, 100)
        self.progress.setValue(runner.progress(now))
        message = "等待指令" if runner.phase == "ready" else runner.message
        self.message.setText(message)
        self.message.setToolTip(message)


class MainWindow(W.QMainWindow):
    DESIGN_WIDTH = 1430
    DESIGN_HEIGHT = 880

    def __init__(self, store_path, transport=None, legacy=None):
        super().__init__()
        self.setWindowTitle("赛力斯 · 四足机器狗能量管理平台")
        self.resize(self.DESIGN_WIDTH, self.DESIGN_HEIGHT)
        self.setMinimumSize(1020, 680)
        self._leave = False
        self._close_dialog_open = False
        self._theme_name = "dark"
        self._ui_language = "zh"
        self._active_page = None
        self._ui_scale = 1
        self.data_directory = store_path.parent
        self.thermal_monitor = None
        journal = None
        journal_error = ""
        try:
            journal = Journal(store_path.parent / "events.sqlite3")
        except sqlite3.Error as exc:
            journal_error = f"本地日志不可用：{exc}"
        self.session = ControlSession(transport if transport is not None else SimulatedTransport(), self, journal)
        store = ScenarioStore(store_path)
        store_error = ""
        try:
            source = ScenarioStore(legacy) if legacy and legacy.is_file() and not store_path.exists() else store
            source.load()
            store.items = dict(source.items)
        except (ValueError, OSError) as exc:
            store_error = str(exc)
        self.overview = Overview(self.go_to)
        self.manual = ManualPage(self.session)
        self.tests = TestsPage(self.session, store, store_error)
        self.inspector = Inspector()
        self.telemetry = TelemetryPage()
        self.devices = DevicesPage(self.session, self._thermal_owns_input)
        self.logs = LogPage(journal, journal_error)
        self.thermal_page = W.QWidget()
        self.thermal_layout = W.QVBoxLayout(self.thermal_page)
        self.thermal_layout.setContentsMargins(0, 0, 0, 0)
        self.thermal_hint = text("正在加载热管理监控…", "muted")
        self.thermal_hint.setWordWrap(True)
        self.thermal_layout.addWidget(self.thermal_hint)
        self.thermal_retry = action("重新加载", self._load_thermal)
        self.thermal_layout.addWidget(self.thermal_retry, 0, C.Qt.AlignLeft)
        self.thermal_retry.hide()
        self._log_dirty = True
        self.pages = {"overview": self.overview, "telemetry": self.telemetry, "robot": self.manual,
                      "tests": self.tests, "devices": self.devices, "logs": self.logs, "thermal": self.thermal_page}
        self.stack = W.QStackedWidget()
        self.stack.setMinimumWidth(482)
        for page in self.pages.values():
            self.stack.addWidget(self._scroll_page(page))
        self._build_layout()
        self._layout_scale = LayoutScale(self.centralWidget())
        self._resize_workspace()
        self._set_theme("dark")
        self.go_to("overview")
        self.session.event_added.connect(self.inspector.record)
        self.session.event_added.connect(self._mark_logs_dirty)
        self.session.updated.connect(self._refresh)
        self.session.record("系统", f"{self.session.transport.label}已就绪")
        self.session.tick()
        self.session.timer.start()

    def _scroll_page(self, page):
        body = W.QWidget()
        body.setObjectName("scrollBody")
        body.setMinimumWidth(457)
        layout = W.QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.addWidget(page)
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        return scroll

    def _thermal_owns_input(self, kind):
        return self.thermal_monitor is not None and self.thermal_monitor.owns_input(kind)

    def _load_thermal(self):
        if self.thermal_monitor is not None:
            return
        try:
            if API_NAME != "PySide6":
                raise RuntimeError("热管理监控需要 PySide6，请使用项目的 PySide6 环境启动。")
            from saidog.UI_main import ThermalMonitor

            monitor = ThermalMonitor.from_config(self.data_directory, self.devices.input_active)
        except (ImportError, OSError, ValueError, RuntimeError) as exc:
            self.thermal_hint.setText(f"热管理监控加载失败\n{exc}")
            self.thermal_retry.show()
            self.session.record("热管理", "模块加载失败", str(exc))
            return
        self.thermal_monitor = monitor
        monitor.apply_colors(PALETTES[self._theme_name])
        self.thermal_hint.hide()
        self.thermal_retry.hide()
        self.thermal_layout.addWidget(monitor)
        monitor.status_message.connect(lambda message: self.session.record("热管理", message))
        monitor.shutdown_finished.connect(self.close, C.Qt.QueuedConnection)

    def _build_layout(self):
        shell = W.QWidget()
        shell.setObjectName("content")
        top = W.QVBoxLayout(shell)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(0)
        self.toolbar = self._toolbar()
        top.addWidget(self.toolbar)
        workspace = W.QHBoxLayout()
        workspace.setSpacing(0)
        self.sidebar = self._navigation()
        workspace.addWidget(self.sidebar)
        center = W.QHBoxLayout()
        center.setContentsMargins(15, 13, 13, 13)
        center.setSpacing(0)
        self.work_area = PanelSplit(
            C.Qt.Horizontal, self._workspace_split,
            "调整右侧反馈区宽度",
        )
        self.work_area.addWidget(self.stack)
        self.work_area.addWidget(self.inspector)
        center.addWidget(self.work_area, 1)
        workspace.addLayout(center, 1)
        top.addLayout(workspace, 1)
        self.footer = self._footer()
        top.addWidget(self.footer)
        self.setCentralWidget(shell)

    def _workspace_split(self, width):
        return width - max(round(282 * self._ui_scale), min(round(510 * self._ui_scale), round(width * 0.25)))

    def _resize_workspace(self):
        fit = min(self.width() / self.DESIGN_WIDTH, self.height() / self.DESIGN_HEIGHT)
        factor = max(1, round(fit * 20) / 20)
        if factor != self._ui_scale:
            self._ui_scale = factor
            self._layout_scale.apply(factor)
            self.work_area.set_ui_scale(factor)
            self.overview.panels.set_ui_scale(factor)
            self.overview.plot.set_ui_scale(factor)
            self.tests.set_ui_scale(factor)
            self.manual.set_ui_scale(factor)
            self._set_theme(self._theme_name)
            self.inspector.set_ui_scale(factor)
        self.sidebar.setFixedWidth(max(156, min(round(172 * factor), round(self.width() * 0.12))))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_layout_scale"):
            self._resize_workspace()

    def _toolbar(self):
        bar = W.QFrame()
        bar.setObjectName("top")
        layout = W.QHBoxLayout(bar)
        layout.setContentsMargins(14, 7, 13, 7)
        layout.setSpacing(10)
        bar.setFixedHeight(58)
        self.brand_mark = text()
        self.brand_mark.setObjectName("seresLogo")
        self.brand_mark.setAlignment(C.Qt.AlignCenter)
        self.brand_mark.setFixedSize(58, 44)
        self.brand = G.QIcon(str(Path(__file__).resolve().parent / "assets" / "seres-logo.png"))
        self.setWindowIcon(self.brand)
        layout.addWidget(self.brand_mark)
        title = W.QVBoxLayout()
        title.setSpacing(0)
        title.addWidget(text("四足机器狗测试控制台", "brand"))
        title.addWidget(text("赛力斯  /  测试与采集", "small"))
        layout.addLayout(title)
        layout.addSpacing(12)
        self.path = text("设备总览", "muted")
        layout.addWidget(self.path)
        layout.addStretch(1)
        self.connect_btn = action("连接自研机器狗", self._connection_action)
        layout.addWidget(self.connect_btn)
        self.language_btn = action("English", self._toggle_language)
        layout.addWidget(self.language_btn)
        self.theme_button = action("切换浅色", self._toggle_theme)
        layout.addWidget(self.theme_button)
        self.stop_btn = action("停止运行", self.session.stop, "stop")
        layout.addWidget(self.stop_btn)
        self.emergency_btn = action("软件急停", self.session.emergency_stop, "emergency")
        self.emergency_btn.setToolTip("锁定上位机运动操作，并通过当前控制链路请求停止。")
        layout.addWidget(self.emergency_btn)
        self.reset_stop_btn = action("解除急停", self._reset_emergency)
        layout.addWidget(self.reset_stop_btn)
        return bar

    def _reset_emergency(self):
        if self.session.runner.can_reset_emergency(monotonic()):
            if ask(self, display("解除软件急停", self._ui_language),
                   display("确认设备已停稳、现场条件允许后解除急停。是否解除？", self._ui_language)):
                self.session.reset_emergency()

    def _navigation(self):
        side = W.QFrame()
        side.setObjectName("side")
        layout = W.QVBoxLayout(side)
        layout.setContentsMargins(11, 17, 11, 11)
        layout.setSpacing(8)
        layout.addWidget(text("工作区", "small"))
        self.navigator = {}
        self.navigation_group = W.QButtonGroup(self)
        self.robot_menu = W.QWidget()
        children = W.QVBoxLayout(self.robot_menu)
        children.setContentsMargins(14, 0, 0, 0)
        children.setSpacing(4)
        for key, title in PAGES.items():
            if key == "robot":
                self.robot_section = action(title, self._toggle_robot_menu, "nav")
                self.robot_section.setCheckable(True)
                self.robot_section.setMinimumHeight(36)
                self.robot_section.setAccessibleName(title)
                layout.addWidget(self.robot_section)
                layout.addWidget(self.robot_menu)
                self.robot_menu.hide()
            destination = children if key in ROBOT_PAGES else layout
            title = ROBOT_PAGES.get(key, title)
            item = action(title, lambda _, page=key: self.go_to(page), "nav")
            item.setCheckable(True)
            item.setMinimumHeight(36)
            destination.addWidget(item)
            self.navigation_group.addButton(item)
            self.navigator[key] = item
        layout.addSpacing(7)
        layout.addWidget(line())
        layout.addWidget(text("设备", "small"))
        device, box = card("inset", spacing=2, margins=(8, 6, 8, 7))
        box.addWidget(text("赛力斯机器狗", "section"))
        self.device_state = text("等待反馈", "small")
        box.addWidget(self.device_state)
        layout.addWidget(device)
        layout.addStretch(1)
        return side

    def _toggle_robot_menu(self, expanded):
        self.robot_menu.setVisible(expanded)
        self._update_nav_icons()
        if expanded and self._active_page not in ROBOT_PAGES:
            self.go_to("robot")

    def _footer(self):
        bar = W.QFrame()
        bar.setObjectName("foot")
        bar.setFixedHeight(30)
        layout = W.QHBoxLayout(bar)
        layout.setContentsMargins(14, 0, 14, 0)
        self.footer_link = text("等待设备反馈", "small")
        self.footer_phase = text("就绪", "small")
        layout.addWidget(self.footer_link)
        layout.addStretch(1)
        layout.addWidget(self.footer_phase)
        return bar

    def _set_theme(self, name):
        self._theme_name = name
        colors = PALETTES[name]
        self.setStyleSheet(theme(colors, self._ui_scale))
        if self.thermal_monitor is not None:
            self.thermal_monitor.apply_colors(colors)
        self.manual.set_ui_scale(self._ui_scale)
        self.overview.apply_colors(colors)
        self.manual.robot.set_colors(colors)
        self.work_area.set_handle_colors(colors)
        self.overview.panels.set_handle_colors(colors)
        self.brand_mark.setPixmap(self.brand.pixmap(round(50 * self._ui_scale), round(38 * self._ui_scale)))
        self._update_nav_icons()
        self.theme_button.setText("切换浅色" if name == "dark" else "切换深色")
        theme_size = round(17 * self._ui_scale)
        self.theme_button.setIconSize(C.QSize(theme_size, theme_size))
        self.theme_button.setIcon(icon("sun" if name == "dark" else "moon", colors["muted"], theme_size))

    def _update_nav_icons(self):
        colors = PALETTES[self._theme_name]
        size = round(19 * self._ui_scale)
        for key, item in self.navigator.items():
            item.setIconSize(C.QSize(size, size))
            item.setIcon(icon("telemetry" if key == "thermal" else key,
                              colors["bright"] if key == self._active_page else colors["muted"], size))
        arrow = W.QStyle.SP_ArrowDown if self.robot_section.isChecked() else W.QStyle.SP_ArrowRight
        self.robot_section.setIcon(self.style().standardIcon(arrow))

    def _connection_action(self):
        transport = self.session.transport
        if isinstance(transport, SimulatedTransport):
            self.devices._connect_dog()
            if isinstance(self.session.transport, SimulatedTransport):
                self.go_to("devices")
        elif isinstance(transport, SDKTransport):
            try:
                if transport.closed:
                    self.session.select_sdk(transport.argv, transport.control)
                else:
                    self.session._check_switch()
                    transport.shutdown()
                    self.session.record("通信", "已断开连接")
                    self.session.tick()
            except ValueError as exc:
                warn(self, "设备连接", str(exc))
        elif isinstance(transport, SeresUdpTransport):
            try:
                if transport.closed:
                    self.session.select_transport(SeresUdpTransport(*transport.endpoint))
                else:
                    self.session._check_switch()
                    transport.shutdown()
                    self.session.record("通信", "已断开连接")
                    self.session.tick()
            except ValueError as exc:
                warn(self, "设备连接", str(exc))

    def _toggle_language(self):
        self._ui_language = "en" if self._ui_language == "zh" else "zh"
        self.language_btn.setText("中文" if self._ui_language == "en" else "English")
        translate_widgets(self, self._ui_language)
        self._update_page_path()
        self._refresh()

    def _mark_logs_dirty(self, *_):
        self._log_dirty = True

    def _toggle_theme(self):
        self._set_theme("light" if self._theme_name == "dark" else "dark")
        translate_widgets(self, self._ui_language)

    def go_to(self, key):
        self._active_page = key
        if key in ROBOT_PAGES:
            self.robot_section.setChecked(True)
            self.robot_menu.show()
        self.navigator[key].setChecked(True)
        self._update_page_path()
        if key == "logs":
            self._log_dirty = True
        self.stack.setCurrentIndex(tuple(self.pages).index(key))
        self.inspector.setVisible(key in ("overview", "robot", "tests"))
        if key == "thermal":
            self._load_thermal()
        self._update_nav_icons()
        self._refresh()

    def _update_page_path(self):
        key = self._active_page
        titles = ("机器狗控制", ROBOT_PAGES[key]) if key in ROBOT_PAGES else (PAGES[key],)
        self.path.setText(" / ".join(display(title, self._ui_language) for title in titles))

    def _refresh(self):
        state = self.session.state
        runner = self.session.runner
        self.overview.robot.set_state(state)
        self.manual.robot.set_state(state)
        if self._active_page == "overview":
            self.overview.update_device(state, tuple(self.session.samples), self.session.now, self.session.transport)
        if self._active_page == "telemetry":
            self.telemetry.update_data(state, self.session.transport, self.session.now)
        self.devices.update_data(self.session.now)
        if self._active_page == "logs" and self._log_dirty:
            self.logs.refresh()
            self._log_dirty = False
        if self.session.journal_error:
            self.logs.status.setText(self.session.journal_error)
        self.inspector.update_device(state, runner, self.session.now)
        self.manual.refresh()
        self.tests.refresh()
        self.stop_btn.setEnabled(runner.can_stop(self.session.now))
        retry_stop = runner.phase == "failed" and runner.stop_unconfirmed
        self.stop_btn.setText("重试停止" if retry_stop else "停止运行")
        self.emergency_btn.setText("急停已锁定" if runner.emergency_latched else "软件急停")
        self.reset_stop_btn.setVisible(runner.emergency_latched)
        self.reset_stop_btn.setEnabled(runner.can_reset_emergency(self.session.now))
        transport = self.session.transport
        if isinstance(transport, SimulatedTransport):
            self.connect_btn.setText("连接自研机器狗")
        else:
            self.connect_btn.setText("连接" if transport.closed else "断开连接")
        if isinstance(transport, SeresUdpTransport) and not transport.closed and interface_fields(state):
            connectivity = "反馈在线"
        elif isinstance(transport, SeresUdpTransport) and transport.closed:
            connectivity = "已离线"
        else:
            connectivity = "等待周期帧"
        self.device_state.setText(connectivity)
        self.footer_link.setText(f"{self.session.transport.label}   /   {connectivity}")
        phase = phase_label(runner)
        self.footer_phase.setText(f"急停锁定 · {phase}" if runner.emergency_latched else phase)
        if self._ui_language == "en":
            translate_widgets(self, "en", active_page=self.pages[self._active_page])
        if self._leave and not runner.active:
            if not runner.stop_unconfirmed and state is not None and state.stopped:
                C.QTimer.singleShot(0, self.close)
            else:
                self._leave = False

    def closeEvent(self, event):
        if self.thermal_monitor is not None and self.thermal_monitor.closing:
            if not self.thermal_monitor.shutdown_complete:
                event.ignore()
                return
            self._finish_close(event)
            return
        if self._close_dialog_open:
            event.ignore()
            return
        runner = self.session.runner
        if not self._leave:
            self._close_dialog_open = True
            try:
                if not self.tests.can_discard():
                    event.ignore()
                    return
                if runner.stop_unconfirmed and not runner.active and not ask(
                    self, "停止状态未确认", "请在设备端确认已停止。是否仍要退出上位机？",
                ):
                    event.ignore()
                    return
            finally:
                self._close_dialog_open = False
        if runner.active or (not runner.stop_unconfirmed and runner.can_stop(self.session.now)):
            self._leave = True
            self.session.stop()
            event.ignore()
            return
        self.session.timer.stop()
        self.session.record("系统", "关闭控制台")
        self.inspector.log.clear()
        self.devices.close_readers()
        if self.thermal_monitor is not None and not self.thermal_monitor.stop_on_quit():
            # 运动停止确认已完成，禁止清理期间下发新任务。
            self.centralWidget().setEnabled(False)
            self.footer_phase.setText("正在停止热管理采集…")
            event.ignore()
            return
        self._finish_close(event)

    def _finish_close(self, event):
        transport = self.session.transport
        if isinstance(transport, SDKTransport):
            self.footer_phase.setText("正在确认桥接停止…")
            transport.shutdown()
        elif isinstance(transport, SeresUdpTransport):
            self.footer_phase.setText("正在确认机器狗停止…")
            transport.shutdown()
        super().closeEvent(event)


def main():
    app = W.QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setOrganizationName("SERES-Go2")
    app.setApplicationName("ControlDesk")
    data = Path(C.QStandardPaths.writableLocation(C.QStandardPaths.AppLocalDataLocation))
    try:
        data.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        warn(None, "无法打开应用数据目录", str(exc))
        return 1
    lock = C.QLockFile(str(data / "ControlDesk.lock"))
    # A live process keeps the lock. After a crash, allow a new window once the lock is 30 seconds old.
    lock.setStaleLockTime(30_000)
    if not lock.tryLock(0):
        message = ("控制台已启动，请切回现有窗口。" if lock.error() == C.QLockFile.LockFailedError
                   else f"无法锁定应用数据目录：{data}")
        warn(None, "无法启动控制台", message)
        return 1
    try:
        window = MainWindow(data / "motion_scenarios.json",
                            legacy=data.parent / "MotionControl" / "motion_scenarios.json")
        window.show()
        return app.exec_()
    finally:
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
