"""Compact status tags that sit above the agent badges."""

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPen, QRadialGradient
from PyQt5.QtWidgets import QWidget

from .paper_plane import tinted


TAG_WIDTH = 58
TAG_HEIGHT = 22
STATE_STYLE = {
    "working": ("#F59E0B", "工作中", 110, "#F5C77B"),
    "waiting": ("#10B981", "待命", 87, "#90DFBF"),
    "idle": ("#94A3B8", "空闲", 51, "#ADB8C7"),
    "offline": ("#64748B", "离线", 38, "#8793A5"),
}


class StatusTag(QWidget):
    def __init__(self, agent_name: str, parent: QWidget):
        super().__init__(parent)
        self.setFixedSize(TAG_WIDTH, TAG_HEIGHT)
        self._agent_name = agent_name
        self._font = QFont("Microsoft YaHei UI")
        self._font.setPointSizeF(7.8)
        self.set_state("offline")

    def set_state(self, state: str) -> None:
        self.state = state
        self._breath = 0.0
        label = STATE_STYLE[state][1]
        description = f"{self._agent_name} · {label}"
        self.setAccessibleName(description)
        self.setToolTip(description)
        self.update()

    def set_breath(self, intensity: float) -> None:
        self._breath = intensity
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        body = QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5)
        color, label, border_alpha, text_color = STATE_STYLE[self.state]
        accent = QColor(color)
        offline = self.state == "offline"

        painter.setPen(Qt.NoPen)
        for spread, alpha in ((1.5, 13), (0.75, 24)):
            painter.setBrush(QColor(0, 0, 0, alpha))
            shadow = body.adjusted(-spread, -spread, spread, spread).translated(0, 0.5)
            painter.drawRoundedRect(shadow, 9 + spread, 9 + spread)
        painter.setPen(QPen(tinted(accent, border_alpha / 255), 1))
        painter.setBrush(QColor(17, 19, 26, 205 if offline else 235))
        painter.drawRoundedRect(body, 9, 9)

        painter.setFont(self._font)
        text_width = painter.fontMetrics().horizontalAdvance(label)
        dot = QPointF(body.center().x() - (text_width + 4) / 2, body.center().y())
        self._paint_dot(painter, dot, accent)
        painter.setPen(QColor(text_color))
        text_box = QRectF(dot.x() + 6.5, body.top(), text_width + 1, body.height())
        painter.drawText(text_box, Qt.AlignLeft | Qt.AlignVCenter, label)

    def _paint_dot(self, painter: QPainter, dot: QPointF, color: QColor) -> None:
        if self.state == "offline":
            painter.setPen(QPen(color, 0.9))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(dot, 2.1, 2.1)
            return

        painter.setPen(Qt.NoPen)
        if self.state in ("working", "waiting"):
            spread = 3.9 + self._breath * 1.9
            glow = QRadialGradient(dot, spread)
            glow.setColorAt(0, tinted(color, 0.32 + self._breath * 0.57))
            glow.setColorAt(1, tinted(color, 0))
            painter.setBrush(glow)
            painter.drawEllipse(dot, spread, spread)
        painter.setBrush(color)
        painter.drawEllipse(dot, 2.15, 2.15)
