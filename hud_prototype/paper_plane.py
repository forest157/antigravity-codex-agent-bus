"""Vector flight track and queued paper-plane animations."""

from __future__ import annotations

import math
from collections import deque

from PyQt5.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PyQt5.QtWidgets import QWidget

from .bus_watcher import Message


Point = tuple[float, float]
FLIGHT_DURATION_MS = 1350
SUBJECT_HOLD_MS = 4500
IDLE_LABEL = "Agent Bus"
GEMINI_ACCENT = "#7C8CFF"
GPT_ACCENT = "#10B981"
ACCENTS = {"antigravity": GEMINI_ACCENT, "codex": GPT_ACCENT}


def bezier_point(start: Point, control: Point, end: Point, t: float) -> Point:
    """Evaluate a quadratic Bézier curve at t."""
    u = 1.0 - t
    return (
        u * u * start[0] + 2 * u * t * control[0] + t * t * end[0],
        u * u * start[1] + 2 * u * t * control[1] + t * t * end[1],
    )


def bezier_tangent_angle(start: Point, control: Point, end: Point, t: float) -> float:
    """Return the tangent angle in Qt screen coordinates, in degrees."""
    dx = (1.0 - t) * (control[0] - start[0]) + t * (end[0] - control[0])
    dy = (1.0 - t) * (control[1] - start[1]) + t * (end[1] - control[1])
    return math.degrees(math.atan2(dy, dx))


def tinted(color: QColor, alpha: float) -> QColor:
    result = QColor(color)
    result.setAlphaF(alpha)
    return result


class FlightTrackWidget(QWidget):
    arrived = pyqtSignal(str)
    frame_changed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumWidth(160)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._queue: deque[Message] = deque()
        self.active_message: Message | None = None
        self.progress = 0.0
        self._subject = ""
        self._elapsed = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._subject_timer = QTimer(self)
        self._subject_timer.setSingleShot(True)
        self._subject_timer.timeout.connect(self.clear_subject)

    @property
    def display_label(self) -> str:
        subject = self.active_message.subject if self.active_message else self._subject
        return " ".join(subject.split()) or IDLE_LABEL

    def clear_subject(self) -> None:
        self._subject_timer.stop()
        if self._subject:
            self._subject = ""
            self.update()

    def stop(self) -> None:
        self._timer.stop()
        self._subject_timer.stop()

    def set_recent_subject(self, subject: str) -> None:
        self._subject_timer.stop()
        self._subject = subject
        self.update()

    def enqueue(self, message: Message) -> None:
        self._queue.append(message)
        if self.active_message is None:
            self._start_next()

    def _start_next(self) -> None:
        self._subject_timer.stop()
        self.active_message = self._queue.popleft() if self._queue else None
        self.progress = 0.0
        if self.active_message is None:
            self._timer.stop()
            if self._subject.strip():
                self._subject_timer.start(SUBJECT_HOLD_MS)
        else:
            self._subject = self.active_message.subject
            self._elapsed.start()
            self._timer.start()
        self.update()
        self.frame_changed.emit()

    def _tick(self) -> None:
        self.advance(self._elapsed.restart())

    def advance(self, elapsed_ms: float) -> None:
        """Advance the active flight by the elapsed time since its last frame."""
        if self.active_message is None:
            return
        self.progress = min(1.0, self.progress + elapsed_ms / FLIGHT_DURATION_MS)
        if self.progress >= 1.0:
            self.arrived.emit(self.active_message.recipient)
            self._start_next()
            return
        self.update()
        self.frame_changed.emit()

    def _curve(self, forward: bool) -> tuple[Point, Point, Point]:
        start = (9.0, 22.0)
        end = (self.width() - 9.0, 22.0)
        if not forward:
            start, end = end, start
        return start, (self.width() / 2.0, 0.0), end

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bridge = QPen(QColor(255, 255, 255, 20), 1.0, Qt.CustomDashLine, Qt.RoundCap)
        bridge.setDashPattern([0.65, 4.9])
        painter.setPen(bridge)
        painter.drawLine(QPointF(3.0, 22.0), QPointF(self.width() - 3.0, 22.0))

        font = QFont("Segoe UI")
        font.setPixelSize(11)
        painter.setFont(font)
        subject = self.active_message.subject if self.active_message else self._subject
        label = " ".join(subject.split())
        painter.setPen(QColor("#D4D4D8" if label else "#92939C"))
        text = painter.fontMetrics().elidedText(label or IDLE_LABEL, Qt.ElideRight, self.width() - 12)
        painter.drawText(QRectF(6, 28, self.width() - 12, 16), Qt.AlignCenter, text)

        if self.active_message is None:
            return
        forward = self.active_message.sender == "antigravity"
        curve = self._curve(forward)
        color = QColor(ACCENTS[self.active_message.sender])
        # Ease both ends without stopping in the middle of the arc.
        t = self.progress * self.progress * (3.0 - 2.0 * self.progress)
        self._draw_trail(painter, curve, t, color)
        x, y = bezier_point(*curve, t)
        self._draw_plane(painter, QPointF(x, y), bezier_tangent_angle(*curve, t), color)

    @staticmethod
    def _draw_trail(painter: QPainter, curve: tuple[Point, Point, Point], t: float, color: QColor) -> None:
        first = max(0.0, t - 0.26)
        segments = 20
        for index in range(segments):
            strength = (index + 1) / segments
            a = first + (t - first) * index / segments
            b = first + (t - first) * strength
            begin, end = QPointF(*bezier_point(*curve, a)), QPointF(*bezier_point(*curve, b))
            painter.setPen(QPen(tinted(color, 0.11 * strength**2), 1.0 + 3.3 * strength, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(begin, end)
            painter.setPen(QPen(tinted(color, 0.64 * strength**2), 0.5 + strength, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(begin, end)

        for index in range(8):
            age = (index / 8 + t * 1.25) % 1.0
            at = t - 0.24 * age - 0.035
            if at <= 0:
                continue
            x, y = bezier_point(*curve, at)
            y += math.sin(index * 2.4) * (2.0 + 6.0 * age)
            shine = 0.6 * (1.0 - age)
            if index % 3 == 0:
                painter.setPen(QPen(tinted(color.lighter(152), shine), 0.7))
                painter.drawLine(QPointF(x - 1.2, y), QPointF(x + 1.2, y))
                painter.drawLine(QPointF(x, y - 1.2), QPointF(x, y + 1.2))
            else:
                painter.setPen(Qt.NoPen)
                painter.setBrush(tinted(color, shine))
                painter.drawEllipse(QPointF(x, y), 0.55, 0.55)

    @staticmethod
    def _draw_plane(painter: QPainter, center: QPointF, angle: float, color: QColor) -> None:
        painter.save()
        painter.translate(center)
        painter.rotate(angle)
        outline = QPainterPath(QPointF(-8, -4.6))
        outline.lineTo(9, 0)
        outline.lineTo(-7, 5.1)
        outline.lineTo(-4.2, 0.6)
        outline.closeSubpath()
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(tinted(color, 0.18), 4.0, Qt.SolidLine, Qt.SquareCap, Qt.RoundJoin))
        painter.drawPath(outline)
        painter.setPen(Qt.NoPen)
        painter.setBrush(Qt.white)
        painter.drawPath(outline)
        painter.setBrush(color)
        painter.drawPolygon(QPolygonF([QPointF(-4.2, 0.6), QPointF(9, 0), QPointF(-7, 5.1)]))
        painter.restore()
