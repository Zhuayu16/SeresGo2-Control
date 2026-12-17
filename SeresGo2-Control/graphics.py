"""URDF pose preview and sampled speed chart."""

import math
from time import monotonic
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import numpy as np
from qtpy import QtCore as C
from qtpy import QtGui as G
from qtpy import QtWidgets as W

from appearance import PALETTES
from go2_model import URDF_PATH, load_model
from localization import display
from go2_render import detail_renderer
from motor_overlay import MotorOverlay


def camera_axes(azimuth, elevation, roll):
    azimuth, elevation, roll = map(math.radians, (azimuth, elevation, roll))
    c = math.cos(elevation)
    direction = np.array((c * math.cos(azimuth), c * math.sin(azimuth), math.sin(elevation)))
    right = np.array((-math.sin(azimuth), math.cos(azimuth), 0))
    up = np.cross(direction, right)
    return np.column_stack((right * math.cos(roll) + up * math.sin(roll),
                            up * math.cos(roll) - right * math.sin(roll), direction))


CAMERA_TARGET = np.array((0.03, 0, 0.19))
CAMERA_DISTANCE = 2.2
LIGHT = np.array((0.24, -0.38, 0.89))


def view_projection(camera, width, height, zoom, side):
    eye = CAMERA_TARGET + CAMERA_DISTANCE * camera[:, 2]
    view = np.eye(4)
    view[:3, :3] = camera.T
    view[:3, 3] = -(camera.T @ eye)
    scale = min(width / 0.98, height / 0.64) * zoom
    sx, sy = 2 * scale / width, 2 * scale / height
    near, far = 0.1, 5.0
    projection = np.zeros((4, 4))
    if side:
        projection[0, 0], projection[1, 1] = sx, sy
        projection[2, 2], projection[2, 3] = -2 / (far - near), -(far + near) / (far - near)
        projection[3, 3] = 1
    else:
        projection[0, 0], projection[1, 1] = sx * CAMERA_DISTANCE, sy * CAMERA_DISTANCE
        projection[2, 2], projection[2, 3] = -(far + near) / (far - near), -2 * far * near / (far - near)
        projection[3, 2] = -1
    return projection @ view


class RobotView(W.QWidget):
    def __init__(self):
        super().__init__()
        self.colors = PALETTES["dark"]
        self.state = None
        self.last_state = None
        self.sampled_at = 0.0
        self.freeze_at = 0.0
        self.side = False
        self.drag_at = None
        self.press_at = None
        self.dragged = False
        self.detail_failed = False
        self.reset_camera()
        self.timer = C.QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.update)
        self.setMinimumSize(420, 280)
        self.setAccessibleName("机器狗运动模拟")
        try:
            self.model = load_model()
        except (OSError, ParseError, ValueError, KeyError, BadZipFile) as exc:
            self.model = None
            self.setToolTip(str(exc))
        else:
            self.setToolTip(f"左键拖动旋转视角，右键拖动滚转，滚轮缩放，双击复位\n{URDF_PATH}")
        self.motor_overlay = MotorOverlay(self)
        self.motor_overlay.set_colors(self.colors)

    def set_side_view(self, side):
        self.side = side
        self.reset_camera()

    def reset_camera(self):
        self.azimuth, self.elevation = (-90, 7) if self.side else (-61, 24)
        self.roll = 0.0
        self.zoom = 1.0
        self.update()

    def mousePressEvent(self, event):
        if event.button() in (C.Qt.LeftButton, C.Qt.RightButton):
            self.drag_at = event.position() if hasattr(event, "position") else event.localPos()
            self.press_at = self.drag_at
            self.dragged = False
            self.setCursor(C.Qt.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag_at is None:
            super().mouseMoveEvent(event)
            return
        point = event.position() if hasattr(event, "position") else event.localPos()
        if (point - self.press_at).manhattanLength() > W.QApplication.startDragDistance():
            self.dragged = True
        delta = point - self.drag_at
        self.drag_at = point
        if event.buttons() & C.Qt.RightButton:
            self.roll = (self.roll + delta.x() * 0.5) % 360
        elif event.buttons() & C.Qt.LeftButton:
            self.azimuth = (self.azimuth - delta.x() * 0.45) % 360
            self.elevation = min(89.5, max(-89.5, self.elevation + delta.y() * 0.45))
        else:
            self.drag_at = None
            self.unsetCursor()
            return
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == C.Qt.LeftButton and self.press_at is not None and not self.dragged:
            point = event.position() if hasattr(event, "position") else event.localPos()
            self.motor_overlay.pick(point)
        self.drag_at = None
        self.press_at = None
        self.unsetCursor()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == C.Qt.LeftButton:
            self.reset_camera()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event):
        self.zoom = min(3.0, max(0.45, self.zoom * 1.15 ** (event.angleDelta().y() / 120)))
        self.update()
        event.accept()

    def set_colors(self, colors):
        self.colors = colors
        self.motor_overlay.set_colors(colors)
        self.update()

    def set_state(self, state):
        if state == self.state:
            return
        old = self.state
        if state is None:
            self.freeze_at = self._elapsed()
        else:
            self.last_state = state
            self.sampled_at = monotonic()
        self.state = state
        self.motor_overlay.refresh()
        self._update_timer()
        if (old is None or state is None or old.mode != state.mode
                or old.attitude != state.attitude or old.position != state.position
                or old.motors != state.motors):
            self.update()

    def _elapsed(self):
        return min(0.12, monotonic() - self.sampled_at) if self.state else self.freeze_at

    def _update_timer(self):
        animated = self.model is not None and self.state and self.state.mode in ("walk", "jump")
        if animated and self.isVisible():
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._update_timer()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "motor_overlay"):
            self.motor_overlay.reposition()

    def hideEvent(self, event):
        self.timer.stop()
        self.drag_at = None
        self.unsetCursor()
        super().hideEvent(event)

    def paintEvent(self, _event):
        painter = G.QPainter(self)
        try:
            self._draw(painter)
        finally:
            painter.end()

    def _draw(self, painter):
        p = self.colors
        language = getattr(self.window(), "_ui_language", "zh")
        gradient = G.QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0, G.QColor(p["canvas"]))
        gradient.setColorAt(1, G.QColor(p["inset"]))
        painter.fillRect(self.rect(), gradient)
        painter.setPen(G.QColor(p["line"]))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        if self.model is None:
            painter.setPen(G.QColor(p["red"]))
            painter.drawText(self.rect(), C.Qt.AlignCenter, display("模型加载失败 · 悬停查看原因", language))
            return

        width, height = max(1, self.width()), max(1, self.height())
        camera = camera_axes(self.azimuth, self.elevation, self.roll)
        matrix = view_projection(camera, width, height, self.zoom, self.side)
        half_size = np.array((width / 2, height / 2))

        def project(points):
            clip = points @ matrix[:, :3].T + matrix[:, 3]
            return clip[..., :2] / clip[..., 3, None] * np.array((1, -1)) * half_size + half_size

        self._draw_floor(painter, project)
        frames = self.model.pose(self.last_state, self._elapsed())
        renderer = None if self.detail_failed else detail_renderer()
        if renderer is not None:
            pixel_ratio = self.devicePixelRatioF()
            try:
                image = renderer.render(round(width * pixel_ratio), round(height * pixel_ratio),
                                        matrix, self.model.visuals, frames)
            except (RuntimeError, KeyError):
                self.detail_failed = True
                renderer = None
            else:
                image.setDevicePixelRatio(pixel_ratio)
                painter.drawImage(0, 0, image)
        if renderer is None:
            self._draw_meshes(painter, camera, project, frames)
        self.motor_overlay.draw_markers(painter, frames, project, camera)
        self._draw_axes(painter, camera)
        painter.setPen(G.QColor(p["muted"]))
        painter.drawText(
            self.rect().adjusted(12, 9, -12, -10), C.Qt.AlignTop | C.Qt.AlignLeft,
            f"{display('机器狗模型', language)}  /  {display('原始网格' if renderer else '兼容预览', language)}",
        )
        painter.drawText(self.rect().adjusted(12, 9, -12, -10), C.Qt.AlignTop | C.Qt.AlignRight,
                         display("点击关节查看电机 · 拖动旋转", language))
        if self.state is None:
            painter.setPen(G.QColor(p["red"]))
            painter.drawText(self.rect().adjusted(12, 9, -12, -10),
                             C.Qt.AlignBottom | C.Qt.AlignRight, display("无实时反馈", language))

    def _draw_axes(self, painter, camera):
        center = C.QPointF(42, self.height() - 40)
        labels = "XYZ"
        colors = (self.colors["red"], self.colors["green"], self.colors["bright"])
        painter.setRenderHint(G.QPainter.Antialiasing, True)
        for i in np.argsort(camera[:, 2]):
            x, y, _ = camera[i]
            direction = C.QPointF(x * 23, -y * 23)
            color = G.QColor(colors[i])
            painter.setPen(G.QPen(color, 2))
            painter.drawLine(center, center + direction)
            label = center + direction * 1.22 + C.QPointF(-5, 5)
            painter.drawText(label, labels[i])
        painter.setRenderHint(G.QPainter.Antialiasing, False)

    def _draw_floor(self, painter, project):
        state = self.last_state
        x, y = state.position[:2] if state else (0, 0)
        if state and state.mode == "walk":
            yaw = math.radians(state.attitude[2])
            distance = state.speed * self._elapsed()
            x += distance * math.cos(yaw)
            y += distance * math.sin(yaw)
        step = 0.12
        column, row = math.floor(x / step), math.floor(y / step)
        x, y = x % step, y % step
        painter.setRenderHint(G.QPainter.Antialiasing, True)
        for index in range(-7, 8):
            a, b = index * step - x, index * step - y
            segments = np.array(((a, -0.8, 0), (a, 0.8, 0), (-0.8, b, 0), (0.8, b, 0)))
            points = [C.QPointF(*point) for point in project(segments)]
            painter.setPen(G.QColor(self.colors["line" if (index + column) % 4 == 0 else "grid"]))
            painter.drawLine(points[0], points[1])
            painter.setPen(G.QColor(self.colors["line" if (index + row) % 4 == 0 else "grid"]))
            painter.drawLine(points[2], points[3])
        painter.setRenderHint(G.QPainter.Antialiasing, False)

    def _draw_meshes(self, painter, camera, project, transforms):
        projected, all_faces, depths, colors = [], [], [], []
        offset = 0
        for visual in self.model.visuals:
            transform = transforms[visual.link]
            points = visual.points @ transform[:3, :3].T + transform[:3, 3]
            triangles = points[visual.faces]
            normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
            centers = triangles.mean(axis=1)
            direction = camera[:, 2] if self.side else CAMERA_TARGET + CAMERA_DISTANCE * camera[:, 2] - centers
            facing = np.sum(normals * direction, axis=1) > 1e-12
            normals = normals[facing]
            brightness = np.clip((normals @ LIGHT) / np.linalg.norm(normals, axis=1), 0, 1)
            rgb = 25 + (60 + 153 * brightness[:, None]) * visual.colors[facing]
            colors.extend(rgb.astype(np.uint8).tolist())
            depths.extend(centers[facing] @ camera[:, 2])
            all_faces.extend((visual.faces[facing] + offset).tolist())
            projected.extend(C.QPointF(*point) for point in project(points))
            offset += len(points)

        painter.setPen(C.Qt.NoPen)
        for face in np.argsort(depths):
            a, b, c = all_faces[face]
            painter.setBrush(G.QColor(*colors[face]))
            painter.drawPolygon(G.QPolygonF([projected[a], projected[b], projected[c]]))


class SpeedPlot(W.QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(132)
        self.setAccessibleName("最近 30 秒的纵向速度")
        self.colors = PALETTES["dark"]
        self.samples = ()
        self.now = 0.0
        self.ui_scale = 1

    def set_ui_scale(self, factor):
        self.ui_scale = factor
        self.update()

    def set_samples(self, samples, now):
        self.samples = samples
        self.now = now
        self.update()

    def paintEvent(self, _event):
        p = self.colors
        scale = self.ui_scale
        draw = G.QPainter(self)
        draw.setRenderHint(G.QPainter.Antialiasing)
        plot = C.QRectF(38 * scale, 13 * scale,
                        max(1, self.width() - 54 * scale), max(1, self.height() - 39 * scale))
        draw.fillRect(self.rect(), G.QColor(p["inset"]))
        font = G.QFont("Bahnschrift")
        font.setPointSizeF(8 * scale)
        draw.setFont(font)
        for tenth in (0, 5, 10, 15, 20):
            y = plot.bottom() - tenth / 20 * plot.height()
            draw.setPen(G.QColor(p["grid"]))
            draw.drawLine(C.QPointF(plot.left(), y), C.QPointF(plot.right(), y))
            draw.setPen(G.QColor(p["muted"]))
            draw.drawText(C.QRectF(1, y - 8 * scale, 31 * scale, 16 * scale),
                          C.Qt.AlignRight, f"{tenth / 10:.1f}")
        for seconds in (-30, -20, -10, 0):
            x = plot.left() + (seconds + 30) / 30 * plot.width()
            draw.setPen(G.QColor(p["grid"]))
            draw.drawLine(C.QPointF(x, plot.top()), C.QPointF(x, plot.bottom()))
            draw.setPen(G.QColor(p["muted"]))
            draw.drawText(C.QRectF(x - 15 * scale, plot.bottom() + 4 * scale, 30 * scale, 15 * scale),
                          C.Qt.AlignHCenter, f"{seconds} s")

        draw.save()
        draw.setClipRect(plot.adjusted(-1, -1, 1, 1))
        path = G.QPainterPath()
        end = None
        for timestamp, speed in self.samples:
            if speed is None:
                end = None
                continue
            point = C.QPointF(plot.right() - (self.now - timestamp) / 30 * plot.width(),
                              plot.bottom() - speed / 2 * plot.height())
            if end is None:
                path.moveTo(point)
            else:
                path.lineTo(point)
            end = point
        draw.setPen(G.QPen(G.QColor(p["bright"]), 2 * scale))
        draw.drawPath(path)
        if end is not None:
            draw.setPen(C.Qt.NoPen)
            draw.setBrush(G.QColor(p["bright"]))
            draw.drawEllipse(end, 3 * scale, 3 * scale)
        draw.restore()
        draw.end()
