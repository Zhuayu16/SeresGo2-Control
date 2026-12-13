"""Device connection settings and live diagnostics."""

from qtpy import QtCore as C
from qtpy import QtWidgets as W

from appearance import action, card, controls, text
from motion_control import MOTOR_NAMES, SimulatedTransport
from pages import ask, heading, warn
from project_inputs import InputReader
from sdk_transport import SDKTransport, bridge_command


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
        root.addLayout(heading("实时遥测", "查看运动状态、供电、惯性测量和各关节反馈。"))
        summary, layout = card()
        self.source = text("等待设备反馈", "accent")
        layout.addWidget(self.source)
        grid, self.values = metrics(("地面速度", "机体高度", "横滚 / 俯仰 / 偏航（°）", "电池电量",
                                     "总线电压 / 电流", "运动模式 / 步态代码", "机体速度 XYZ（m/s）",
                                     "陀螺仪 XYZ（rad/s）", "加速度 XYZ（m/s²）", "足端力原始值",
                                     "位置 XYZ（m）", "偏航角速度"))
        layout.addLayout(grid)
        root.addWidget(summary)
        joints, layout = card()
        layout.addWidget(text("关节电机", "section"))
        layout.addWidget(text("SDK2 真机温度的测点类型未标注。扭矩为估算值 tau_est。", "muted"))
        self.table = table(("关节", "温度 °C", "扭矩 N·m", "电流 A", "角度 rad", "角速度 rad/s", "lost 原始值"))
        self.table.horizontalHeader().setSectionResizeMode(0, W.QHeaderView.ResizeToContents)
        self.table.setMinimumHeight(340)
        layout.addWidget(self.table)
        root.addWidget(joints)
        root.addStretch(1)

    def update_data(self, state, transport, now):
        live = state.telemetry if state else None
        if state:
            self.source.setText(f"{transport.label}   ·   {max(0, (now - state.received_at) * 1000):.0f} ms")
        else:
            self.source.setText(f"{transport.label}   ·   等待有效运动反馈")
        def vector(values):
            return " / ".join(number(value) for value in values)

        details = [number(state.speed, 2, " m/s") if state else "—", "—",
                   vector(state.attitude) if state else "—"] + ["—"] * 9
        motors = state.motors if state else ()
        battery = (None,) * 3
        if isinstance(transport, SDKTransport):
            battery, motors = transport.low_snapshot(now)
            details[3:5] = [number(battery[0], 0, "%"),
                            f"{number(battery[1], 1, ' V')} / {number(battery[2], 2, ' A')}"]
        if state:
            details[10] = vector(state.position)
        if live:
            details[1] = number(live.height, 3, " m")
            details[5:] = [f"{live.mode} / {live.gait}", vector(live.velocity), vector(live.gyroscope),
                           vector(live.acceleration), " / ".join(map(str, live.foot_force)),
                           vector(state.position), number(live.yaw_rate, 2, " rad/s")]
        for label, value in zip(self.values, details):
            label.setText(value)
        readings = {motor.joint: motor for motor in motors}
        rows = []
        for key, name in MOTOR_NAMES.items():
            motor = readings.get(key)
            if motor is None:
                rows.append((name, *("—",) * 6))
            else:
                rows.append((name, number(motor.temperature, 1), number(motor.torque), number(motor.current),
                             number(motor.angle, 3), number(motor.angular_velocity), number(motor.lost, 0)))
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
        root.addLayout(heading("设备连接", "配置 Go2 SDK2 网关、温度仪和项目 UDP 数据流。"))
        panel, body = card()
        body.addWidget(text("Unitree Go2 · SDK2 DDS", "section"))
        self.link_state = text("当前使用模拟设备", "accent")
        self.link_state.setWordWrap(True)
        body.addWidget(self.link_state)
        self.host = self._field("host", "", "operator@192.168.123.100")
        self.path = self._field("path", "/opt/seres/seres_go2_bridge")
        self.interface = self._field("interface", "eth0")
        form = W.QFormLayout()
        form.addRow("Linux 网关 SSH", self.host)
        form.addRow("桥接程序路径", self.path)
        form.addRow("Go2 数据网卡", self.interface)
        body.addLayout(form)
        self.control = W.QCheckBox("本次连接允许申请运动控制")
        body.addWidget(self.control)
        body.addLayout(controls(action("连接 / 重连", self._connect, "primary"),
                                action("返回模拟", self._simulate), action("诊断日志", lambda: self.window().go_to("logs")),
                                None))
        self.arm = action("授权本次会话运动控制", self._arm)
        body.addWidget(self.arm)
        tip = text("默认只读。授权后按桥接版本启用 Go2 动作。SDK 应答与设备反馈分别显示。", "muted")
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
        body.addWidget(text("项目自定义 UDP 数据", "section"))
        self.address = self._field("udp-address", "0.0.0.0")
        self.udp_port = self._field("udp-port", "8080")
        self.udp_port.setMaximumWidth(80)
        self.udp_button = action("开始监听", self._udp)
        body.addLayout(controls(text("监听地址"), self.address, self.udp_port, self.udp_button, None))
        self.udp_status = text("未监听 · 收到的字段按报文顺序显示", "muted")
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
            warn(self, "连接 Go2", str(exc))

    def _simulate(self):
        try:
            self.session.select_transport(SimulatedTransport())
        except ValueError as exc:
            warn(self, "切换设备", str(exc))

    def _arm(self):
        transport = self.session.transport
        if not isinstance(transport, SDKTransport):
            return
        if transport.enabled:
            if self.session.runner.active or self.session.runner.manual_motion or self.session.runner.stop_unconfirmed:
                warn(self, "解除授权", "请先完成停止确认。")
                return
            transport.enabled = False
            self.session.record("设备", "本次会话运动授权已解除")
        elif ask(self, "授权真机运动", "确认机器人周围已清空，且现场人员可操作遥控器停止。是否授权本次会话？"):
            self.session.tick()
            state = self.session.state
            if transport.healthy(self.session.now) and state and state.stopped:
                transport.enabled = True
                self.session.record("设备", "本次会话运动授权已开启")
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

    def _udp(self):
        try:
            port = int(self.udp_port.text())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            warn(self, "UDP 数据", "填写 1 到 65535 之间的端口。")
            return
        self._toggle_reader("UDP", self.address.text().strip(), port)

    def update_data(self, now):
        transport = self.session.transport
        state = self.session.state
        if isinstance(transport, SDKTransport):
            if transport.closed:
                link = "桥接已断开 · 请查看运行日志"
            elif not transport.handshake:
                link = "正在建立 SSH / SDK2 桥接"
            else:
                low = bool(transport.low_snapshot(now)[1])
                links = f"运动 DDS {'在线' if state else '等待'}  /  低层 DDS {'在线' if low else '等待'}"
                access = "控制已授权" if transport.enabled else "监测中"
                link = f"{links}  ·  {access}"
            can_arm = transport.control and ((transport.healthy(now) and state and state.stopped) or transport.enabled)
            self.arm.setEnabled(bool(can_arm))
            self.arm.setText("解除运动授权" if transport.enabled else "授权本次会话运动控制")
        else:
            link = "当前使用模拟设备"
            self.arm.setEnabled(False)
        self.link_state.setText(link)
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
            else:
                self.udp_button.setText("停止监听" if alive else "开始监听")
                self.address.setEnabled(not alive)
                self.udp_port.setEnabled(not alive)
                self.udp_status.setText(status)
                payload = ""
                if fresh:
                    sender, fields = sample[1]
                    payload = f"{sender}\n" + "\n".join(f"{index}  {field}" for index, field in enumerate(fields, 1))
                if self.udp_payload.toPlainText() != payload:
                    self.udp_payload.setPlainText(payload)

    def close_readers(self):
        for reader in self.readers.values():
            reader.stop.set()
