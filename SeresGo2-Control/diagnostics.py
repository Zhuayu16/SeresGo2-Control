"""Device connection settings and live diagnostics."""

from qtpy import QtCore as C
from qtpy import QtWidgets as W

from appearance import action, card, controls, text
from motion_control import MOTOR_NAMES, SimulatedTransport
from pages import ask, heading, warn
from project_inputs import InputReader
from sdk_transport import SDKTransport, bridge_command
from seres_udp import COMMAND_PORT, LISTEN_PORT, PROTOCOL_JOINTS, SeresUdpTransport, interface_fields


def number(value, places=2, suffix=""):
    return "—" if value is None else f"{value:.{places}f}{suffix}"


def table(headers):
    result = W.QTableWidget(0, len(headers))
    result.setHorizontalHeaderLabels(headers)
    result.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
    result.verticalHeader().setSectionResizeMode(W.QHeaderView.Fixed)
    result.verticalHeader().setDefaultSectionSize(25)
    result.verticalHeader().hide()
    result.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
    result.setAlternatingRowColors(True)
    return result


def set_rows(table, rows):
    table.setRowCount(len(rows))
    for index, row in enumerate(rows):
        for column, value in enumerate(row):
            item = table.item(index, column)
            if item is None:
                table.setItem(index, column, W.QTableWidgetItem(value))
            elif item.text() != value:
                item.setText(value)


def metrics(labels):
    grid = W.QGridLayout()
    values = []
    for index, name in enumerate(labels):
        panel, body = card("inset", spacing=4)
        body.addWidget(text(name, "muted"))
        value = text("—", "value")
        value.setWordWrap(True)
        body.addWidget(value)
        grid.addWidget(panel, index // 4, index % 4)
        values.append(value)
    return grid, values


class TelemetryPage(W.QWidget):
    def __init__(self):
        super().__init__()
        root = W.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addLayout(heading("实时遥测", "查看 SD1 动作、速度、姿态、电源和关节帧。"))
        summary, layout = card()
        self.source = text("等待 SD1 周期帧", "accent")
        layout.addWidget(self.source)
        grid, self.values = metrics(("动作", "阶段", "纵向速度", "侧向速度", "偏航角速度",
                                     "姿态 R/P/Y · °", "故障", "电量 / 电压 / 电流"))
        layout.addLayout(grid)
        root.addWidget(summary)
        joints, layout = card()
        layout.addWidget(text("关节电机", "section"))
        self.motor_note = text("关节温度、扭矩、电流、角度和角速度按 SD1 关节帧显示。未收到的测点保持空白。", "muted")
        layout.addWidget(self.motor_note)
        self.table = table(("关节", "温度 °C", "扭矩 N·m", "电流 A", "角度 rad", "角速度 rad/s"))
        self.table.horizontalHeader().setSectionResizeMode(0, W.QHeaderView.ResizeToContents)
        self.table.setMinimumHeight(340)
        layout.addWidget(self.table)
        root.addWidget(joints)
        root.addStretch(1)

    def update_data(self, state, transport, now):
        fields = interface_fields(state)
        if fields is None:
            self.source.setText("等待 SD1 周期帧")
            details = ("—",) * 8
            readings = {}
        else:
            self.source.setText(f"{transport.label}   ·   {max(0, (now - state.received_at) * 1000):.0f} ms")
            attitude = " / ".join(number(value, 1) for value in fields["attitude"])
            power = " / ".join((number(fields["soc"], 0, "%"), number(fields["voltage"], 1, " V"),
                                number(fields["current"], 2, " A")))
            details = (fields["action"] or "—", fields["phase"] or "—",
                       number(fields["vx"], 2, " m/s"), number(fields["vy"], 2, " m/s"),
                       number(fields["vyaw"], 3, " rad/s"), attitude, fields["fault"] or "—", power)
            readings = fields["motors"]
        for label, value in zip(self.values, details):
            label.setText(value)
        rows = []
        for key, _name in PROTOCOL_JOINTS:
            motor = readings.get(key)
            label = MOTOR_NAMES[key]
            if motor is None:
                rows.append((label, *("—",) * 5))
            else:
                rows.append((label, number(motor.temperature, 1), number(motor.torque), number(motor.current),
                             number(motor.angle, 3), number(motor.angular_velocity, 3)))
        set_rows(self.table, rows)


class DevicesPage(W.QWidget):
    def __init__(self, session, input_guard=None):
        super().__init__()
        self.session = session
        self.input_guard = input_guard
        self.settings = C.QSettings()
        self.readers = {}
        self.input_status = {}
        root = W.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        root.addLayout(heading("设备连接", "配置机器狗网关、温度仪和 UDP。"))
        panel, body = card()
        body.addWidget(text("赛力斯机器狗", "section"))
        self.link_state = text("当前使用模拟设备", "accent")
        self.link_state.setWordWrap(True)
        body.addWidget(self.link_state)
        self.host = self._field("host", "", "operator@192.168.123.100")
        self.path = self._field("path", "/opt/seres/seres_go2_bridge")
        self.interface = self._field("interface", "eth0")
        form = W.QFormLayout()
        form.addRow("Linux 网关 SSH", self.host)
        form.addRow("桥接程序路径", self.path)
        form.addRow("数据网卡", self.interface)
        body.addLayout(form)
        self.control = W.QCheckBox("本次连接允许申请运动控制")
        body.addWidget(self.control)
        body.addLayout(controls(action("连接 / 重连", self._connect, "primary"),
                                action("返回模拟", self._simulate), action("诊断日志", lambda: self.window().go_to("logs")),
                                None))
        self.arm = action("授权本次会话运动控制", self._arm)
        self.arm_acrobatic = action("授权翻滚、倒立与前扑", self._arm_acrobatic)
        body.addWidget(self.arm)
        body.addWidget(self.arm_acrobatic)
        tip = text("默认只读。行走和常规动作使用本次会话授权。翻滚、倒立和前扑需要另一次授权。", "muted")
        tip.setWordWrap(True)
        body.addWidget(tip)
        root.addWidget(panel)

        panel, body = card()
        body.addWidget(text("UT3200 · 串口温度采集", "section"))
        self.port = self._field("com", "", "例如 COM4")
        self.configure = W.QCheckBox("按项目配置启动 K 型热电偶采样")
        self.serial_button = action("连接仪器", self._serial)
        body.addLayout(controls(text("串口"), self.port, self.serial_button, None))
        body.addWidget(self.configure)
        self.serial_status = text("未连接 · 通道按项目配置显示", "muted")
        self.serial_status.setWordWrap(True)
        body.addWidget(self.serial_status)
        self.serial_table = table(("启用通道", "温度 °C"))
        self.serial_table.setFixedHeight(154)
        body.addWidget(self.serial_table)
        root.addWidget(panel)

        panel, body = card()
        body.addWidget(text("赛力斯自研机器狗 · UDP", "section"))
        self.dog_host = self._field("dog-host", "", "例如 192.168.1.50")
        self.command_port = self._field("dog-port", str(COMMAND_PORT))
        self.listen_port = self._field("listen-port", str(LISTEN_PORT))
        self.command_port.setMaximumWidth(80)
        self.listen_port.setMaximumWidth(80)
        self.dog_button = action("连接自研机器狗", self._connect_dog, "primary")
        body.addLayout(controls(text("机器狗地址"), self.dog_host, self.dog_button, None))
        body.addLayout(controls(text("指令端口"), self.command_port, text("监听端口"), self.listen_port, None))
        note = text("行走、站立和停止走 SD1。状态收在本机 8090，指令发往机器狗 8091。热管理仍用 8080。", "muted")
        note.setWordWrap(True)
        body.addWidget(note)
        self.udp_status = text("未连接 · 授权后才能下发动作", "muted")
        self.udp_status.setWordWrap(True)
        body.addWidget(self.udp_status)
        self.udp_payload = W.QPlainTextEdit()
        self.udp_payload.setReadOnly(True)
        self.udp_payload.setMaximumHeight(125)
        body.addWidget(self.udp_payload)
        root.addWidget(panel)
        root.addStretch(1)

    def _field(self, key, default, placeholder=""):
        field = W.QLineEdit(self.settings.value(f"devices/{key}", default, type=str))
        field.setPlaceholderText(placeholder)
        field.editingFinished.connect(lambda: self.settings.setValue(f"devices/{key}", field.text().strip()))
        return field

    def _connect(self):
        try:
            argv = bridge_command(self.host.text().strip(), self.path.text().strip(),
                                  self.interface.text().strip(), self.control.isChecked())
            self.session.select_sdk(argv, self.control.isChecked())
        except ValueError as exc:
            warn(self, "连接机器狗", str(exc))

    def _simulate(self):
        try:
            self.session.select_transport(SimulatedTransport())
        except ValueError as exc:
            warn(self, "切换设备", str(exc))

    def _connect_dog(self):
        try:
            self.session.select_transport(SeresUdpTransport(
                self.dog_host.text().strip(), self.command_port.text().strip(), self.listen_port.text().strip()))
        except ValueError as exc:
            warn(self, "连接自研机器狗", str(exc))

    def _arm(self):
        transport = self.session.transport
        if not isinstance(transport, (SDKTransport, SeresUdpTransport)):
            return
        if transport.enabled:
            if self.session.runner.active or self.session.runner.manual_motion or self.session.runner.stop_unconfirmed:
                warn(self, "解除授权", "请先完成停止确认。")
                return
            if isinstance(transport, SDKTransport):
                try:
                    transport.set_acrobatic(False)
                except OSError as exc:
                    warn(self, "解除授权", str(exc))
                    return
            transport.enabled = False
            self.session.record("设备", "本次会话运动授权已解除")
        elif ask(self, "授权真机运动", "确认机器人周围已清空，且现场人员可以急停。是否授权本次会话？"):
            self.session.tick()
            state = self.session.state
            if transport.healthy(self.session.now) and state and state.stopped and not state.fault:
                transport.enabled = True
                self.session.record("设备", "本次会话运动授权已开启")
        self.session.tick()

    def _arm_acrobatic(self):
        transport = self.session.transport
        if not isinstance(transport, SDKTransport) or not transport.enabled:
            return
        runner = self.session.runner
        if transport.acrobatic:
            if runner.active or runner.manual_motion or runner.stop_unconfirmed:
                warn(self, "解除翻滚授权", "请先完成停止确认。")
                return
            try:
                transport.set_acrobatic(False)
            except OSError as exc:
                warn(self, "解除翻滚授权", str(exc))
                return
            self.session.record("设备", "翻滚、倒立与前扑授权已解除")
        elif ask(self, "授权翻滚、倒立与前扑",
                 "确认周围空间足够完成翻滚、倒立或前扑，且现场可以急停。是否单独授权？"):
            self.session.tick()
            state = self.session.state
            if transport.healthy(self.session.now) and state and state.stopped:
                try:
                    transport.set_acrobatic(True)
                except OSError as exc:
                    warn(self, "授权翻滚、倒立与前扑", str(exc))
                    return
                self.session.record("设备", "翻滚、倒立与前扑已单独授权")
        self.session.tick()

    def input_active(self, kind):
        reader = self.readers.get(kind)
        return reader is not None and reader.thread.is_alive() and (kind != "UDP" or reader.port == 8080)

    def _toggle_reader(self, kind, *args):
        reader = self.readers.get(kind)
        if reader and reader.thread.is_alive():
            reader.stop.set()
            self.session.record("设备", "停止采集请求", kind)
            return
        if (kind != "UDP" or args[1] == 8080) and self.input_guard and self.input_guard(kind):
            warn(self, "设备连接", "热管理监控正在采集同一资源。请先在该页停止采集。")
            return
        self.readers[kind] = InputReader(kind, *args)
        self.input_status.pop(kind, None)
        self.session.record("设备", "开始连接", kind)

    def _serial(self):
        port = self.port.text().strip()
        reader = self.readers.get("UT3200")
        if (reader and reader.thread.is_alive()) or port:
            self._toggle_reader("UT3200", port, self.configure.isChecked())
        else:
            warn(self, "连接温度仪", "填写仪器所在的串口。")

    def update_data(self, now):
        transport = self.session.transport
        state = self.session.state
        if isinstance(transport, SDKTransport):
            if transport.closed:
                link = "桥接已断开 · 请查看运行日志"
            elif not transport.handshake:
                link = "正在建立网关连接"
            else:
                low = bool(transport.low_snapshot(now)[1])
                links = f"运动 DDS {'在线' if state else '等待'}  /  低层 DDS {'在线' if low else '等待'}"
                if transport.acrobatic:
                    access = "控制已授权 · 翻滚已授权"
                else:
                    access = "控制已授权" if transport.enabled else "监测中"
                link = f"{links}  ·  {access}"
            can_arm = transport.control and ((transport.healthy(now) and state and state.stopped) or transport.enabled)
            self.arm.setEnabled(bool(can_arm))
            self.arm.setText("解除运动授权" if transport.enabled else "授权本次会话运动控制")
            can_acrobatic = transport.enabled and (
                transport.acrobatic or (transport.healthy(now) and state and state.stopped))
            self.arm_acrobatic.setEnabled(bool(can_acrobatic))
            self.arm_acrobatic.setText("解除翻滚授权" if transport.acrobatic else "授权翻滚、倒立与前扑")
        elif isinstance(transport, SeresUdpTransport):
            ready = transport.healthy(now) and state and state.stopped and not state.fault
            if transport.closed:
                link = "自研机器狗 UDP 已断开 · 请查看运行日志"
            elif state and state.fault == "链路中断":
                link = "链路中断 · 已发送停止"
            elif transport.linked(now):
                link = f"SD1 在线  ·  {'控制已授权' if transport.enabled else '监测中'}"
            else:
                link = "正在等待 SD1 周期帧"
            self.arm.setEnabled(bool(transport.enabled or ready))
            self.arm.setText("解除运动授权" if transport.enabled else "授权本次会话运动控制")
            self.arm_acrobatic.setEnabled(False)
            self.arm_acrobatic.setText("授权翻滚、倒立与前扑")
        else:
            link = "当前使用模拟设备"
            self.arm.setEnabled(False)
            self.arm_acrobatic.setEnabled(False)
            self.arm_acrobatic.setText("授权翻滚、倒立与前扑")
        self.link_state.setText(link)
        dog = transport if isinstance(transport, SeresUdpTransport) else None
        connected = dog is not None and not dog.closed
        self.dog_button.setText("重新连接" if dog is not None else "连接自研机器狗")
        self.dog_host.setEnabled(not connected)
        self.command_port.setEnabled(not connected)
        self.listen_port.setEnabled(not connected)
        if dog is None:
            dog_status = "未连接 · 授权后才能下发动作"
            payload = ""
        elif dog.closed:
            dog_status = "已断开 · 请查看运行日志"
            payload = dog.frame_text()
        else:
            dog_status = link
            payload = dog.frame_text()
        self.udp_status.setText(dog_status)
        if self.udp_payload.toPlainText() != payload:
            self.udp_payload.setPlainText(payload)
        for kind, reader in self.readers.items():
            alive = reader.thread.is_alive()
            sample = reader.sample if alive else None
            fresh = sample is not None and now - sample[0] < 3
            status = f"{reader.status}   ·   " + ("正在接收" if fresh else "等待有效数据" if alive else "已关闭")
            if self.input_status.get(kind) != status:
                self.input_status[kind] = status
                self.session.record("设备", status, kind)
            if kind == "UT3200":
                self.serial_button.setText("断开仪器" if alive else "连接仪器")
                self.port.setEnabled(not alive)
                self.configure.setEnabled(not alive)
                self.serial_status.setText(status)
                values = sample[1] if fresh else ()
                set_rows(self.serial_table, [(signal['name'], number(values[signal['ch'] - 1], 1)
                                             if signal['ch'] <= len(values) else "—") for signal in reader.channels])

    def close_readers(self):
        for reader in self.readers.values():
            reader.stop.set()
