"""Motor selection and timestamped readings anchored to the URDF preview."""

import numpy as np
from qtpy import QtCore as C
from qtpy import QtGui as G
from qtpy import QtWidgets as W

from localization import display
from motion_control import MOTOR_NAMES, Runner
from seres_udp import PROTOCOL_JOINTS, READING_SOURCE


def motor_status(state, sample):
    if state is None:
        return "设备离线"
    if sample is None:
        return "暂无电机数据"
    if state.received_at - sample.received_at > Runner.SIGNAL_TIMEOUT:
        return "电机数据已过期"
    return ""


def motor_value(value, unit, status):
    if status or value is None:
        return "—"
    return f"{value:.1f} {unit}"


class MotorOverlay(W.QFrame):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.targets = []
        self.setObjectName("motorOverlay")
        self.setFixedWidth(214)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(9, 8, 9, 8)
        layout.setSpacing(5)
        self.selector = W.QComboBox()
        self.selector.setAccessibleName("预览电机选择")
        for joint, _name in PROTOCOL_JOINTS:
            name = MOTOR_NAMES[joint]
            self.selector.addItem(f"{joint[:2]}  {name}", joint)
        self.selector.currentIndexChanged.connect(self._select)
        layout.addWidget(self.selector)
        self.readings = W.QLabel()
        self.readings.setTextFormat(C.Qt.PlainText)
        self.readings.setAccessibleName("电机温度扭矩电流")
        layout.addWidget(self.readings)
        self.status = W.QLabel()
        self.status.setTextFormat(C.Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.refresh()

    @property
    def joint(self):
        return self.selector.currentData()

    def _select(self):
        self.refresh()
        self.view.update()

    def set_colors(self, colors):
        self.setStyleSheet(
            f"QFrame#motorOverlay {{background:{colors['panel']}; border:1px solid {colors['line']};"
            "border-radius:6px;}"
            f"QFrame#motorOverlay QLabel {{color:{colors['ink']};}}"
        )

    def refresh(self):
        state = self.view.state
        sample = next((item for item in state.motors
                       if item.joint == self.joint and item.source == READING_SOURCE), None) if state else None
        status = motor_status(state, sample)
        temperature = motor_value(sample.temperature if sample else None, "°C", status)
        torque = motor_value(sample.torque if sample else None, "N·m", status)
        current = motor_value(sample.current if sample else None, "A", status)
        self.readings.setText(f"电机温度   {temperature}\n电机扭矩   {torque}\n电机电流   {current}")
        self.status.setText(status or sample.source)
        self.status.setToolTip(self.joint if sample is None else f"{self.joint}\n{sample.source}")
        self.adjustSize()
        self.reposition()

    def reposition(self):
        self.move(max(8, self.view.width() - self.width() - 10), max(40, self.view.height() - self.height() - 34))

    def draw_markers(self, painter, frames, project, camera):
        shown = {name for name, _label in PROTOCOL_JOINTS}
        joints = [joint for joint in self.view.model.joints if joint.name in shown]
        anchors = np.array([frames[joint.child][:3, 3] for joint in joints])
        screen = project(anchors)
        depth = anchors @ camera[:, 2]
        self.targets = []
        painter.save()
        painter.setRenderHint(G.QPainter.Antialiasing, True)
        font = painter.font()
        font.setPointSizeF(8)
        painter.setFont(font)
        metrics = G.QFontMetricsF(font)
        samples = {sample.joint: sample for sample in self.view.state.motors
                   if sample.source == READING_SOURCE} if self.view.state else {}
        ordered = sorted(range(len(joints)), key=lambda i: (joints[i].name == self.joint, depth[i]))
        for i in ordered:
            x, y = screen[i]
            if not np.isfinite((x, y)).all() or not (10 <= x <= self.view.width()-10 and 35 <= y <= self.view.height()-25):
                continue
            name = joints[i].name
            point = C.QPointF(x, y)
            self.targets.append((name, point))
            selected = name == self.joint
            color = G.QColor(self.view.colors["bright"] if selected else self.view.colors["muted"])
            painter.setPen(G.QPen(color, 2 if selected else 1))
            painter.setBrush(G.QColor(self.view.colors["panel"]))
            painter.drawEllipse(point, 6 if selected else 4, 6 if selected else 4)
            if selected:
                sample = samples.get(name)
                status = motor_status(self.view.state, sample)
                temperature = motor_value(sample.temperature if sample else None, "°C", status)
                torque = motor_value(sample.torque if sample else None, "N·m", status)
                axis = display(MOTOR_NAMES[name].split(" · ")[1], getattr(self.window(), "_ui_language", "zh"))
                text = f"{name[:2]} · {axis}  {temperature}  /  {torque}"
                width = metrics.horizontalAdvance(text) + 14
                left = max(8, min(x + 12, self.view.width() - width - 8))
                top = max(35, y - 32)
                bounds = C.QRectF(self.geometry())
                rect = C.QRectF(left, top, width, 23)
                if rect.intersects(bounds):
                    rect.moveLeft(max(8, min(x - width - 12, bounds.left() - width - 8)))
                edge = rect.left() if rect.center().x() > x else rect.right()
                painter.drawLine(point, C.QPointF(edge, rect.center().y()))
                painter.drawRoundedRect(rect, 4, 4)
                painter.drawText(rect, C.Qt.AlignCenter, text)
        painter.restore()

    def pick(self, point):
        candidates = [(name, (point.x()-target.x())**2 + (point.y()-target.y())**2)
                      for name, target in reversed(self.targets)]
        if not candidates:
            return
        name, distance = min(candidates, key=lambda item: item[1])
        if distance <= 18**2:
            index = self.selector.findData(name)
            if index >= 0:
                self.selector.setCurrentIndex(index)
