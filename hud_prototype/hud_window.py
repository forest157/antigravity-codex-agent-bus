"""Floating capsule with presence badges and a recent-message drawer."""

from __future__ import annotations

import math
from datetime import datetime
from html import escape
from pathlib import PureWindowsPath

from PyQt5.QtCore import QElapsedTimer, QPoint, QPointF, QRect, QRectF, Qt, QTimeLine, QTimer, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .brand_icons import draw_gemini, draw_gpt
from .bus_watcher import BusWatcher, HISTORY_LIMIT, Message
from .paper_plane import ACCENTS, FlightTrackWidget, tinted
from .status_tag import STATE_STYLE, TAG_HEIGHT, StatusTag


SHADOW_MARGIN = 10
WIDTH = 376
CAPSULE_HEIGHT = 48
TAG_GAP = 2  # The tag widget adds a further two pixels below its painted body.
STATUS_BAND = TAG_HEIGHT + TAG_GAP
COLLAPSED_HEIGHT = CAPSULE_HEIGHT + STATUS_BAND + 2 * SHADOW_MARGIN
EXPANDED_HEIGHT = 330 + STATUS_BAND
BREATH_PERIOD_MS = 1800
BRAND_LABELS = {"antigravity": "Gemini", "codex": "GPT"}
BRAND_NAMES = {"antigravity": "Gemini (Antigravity)", "codex": "GPT (Codex)"}
BRAND_ICONS = {"antigravity": draw_gemini, "codex": draw_gpt}
FONT = "Segoe UI"


class AgentBadge(QWidget):
    def __init__(self, role: str, parent: QWidget):
        super().__init__(parent)
        self.setFixedWidth(48)
        self.role = role
        self.accent = QColor("#10A37F" if role == "codex" else ACCENTS[role])
        self._activity = 0.0
        self._pulse = 1.0
        self._ripple = QTimeLine(640, self)
        self._ripple.setUpdateInterval(16)
        self._ripple.valueChanged.connect(self._set_pulse)
        self.set_state("offline")

    def set_state(self, state: str) -> None:
        self.state = state
        self._breath = 0.0
        text = f"{BRAND_NAMES[self.role]} · {STATE_STYLE[state][1]}"
        self.setToolTip(text)
        self.setAccessibleName(text)
        self.update()

    def set_activity(self, activity: float) -> None:
        if activity != self._activity:
            self._activity = activity
            self.update()

    def set_breath(self, intensity: float) -> None:
        self._breath = intensity
        self.update()

    def pulse(self) -> None:
        self._ripple.stop()
        self._set_pulse(0.0)
        self._ripple.start()

    def _set_pulse(self, progress: float) -> None:
        self._pulse = progress
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        center = QPointF(self.width() / 2, self.height() / 2)
        fade = 1.0 - self._pulse
        glow_color = self.accent
        glow_strength = max(0.25 * self._activity, 0.20 * fade)
        if self.state == "working":
            glow_color = QColor(STATE_STYLE["working"][0])
            glow_strength = max(glow_strength, 0.10 + 0.26 * self._breath)
        if glow_strength:
            glow = QRadialGradient(center, 24)
            glow.setColorAt(0.67, tinted(glow_color, glow_strength))
            glow.setColorAt(1, tinted(glow_color, 0.0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(center, 24, 24)

        painter.setPen(QPen(QColor(255, 255, 255, 22), 1))
        painter.setBrush(QColor("#171923"))
        painter.drawEllipse(center, 17, 17)
        BRAND_ICONS[self.role](painter, center, 20)

        if self.state == "working":
            painter.setPen(QPen(tinted(glow_color, 0.12 + 0.36 * self._breath), 0.9))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(center, 17.5, 17.5)

        if fade:
            radius = 17.5 + self._pulse * 5.5
            painter.setPen(QPen(tinted(self.accent, 0.62 * fade), 0.95))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(center, radius, radius)


class HoverCloseButton(QWidget):
    """Subtle circular close button that stays hidden until the HUD is hovered."""

    def __init__(self, on_close, parent: QWidget):
        super().__init__(parent)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("关闭悬浮窗")
        self.setAccessibleName("关闭悬浮窗")
        self._on_close = on_close
        self._opacity = 0.0
        self._hovered = False
        self._target = 0.0
        self._start_opacity = 0.0
        self._anim = QTimeLine(140, self)
        self._anim.setUpdateInterval(16)
        self._anim.valueChanged.connect(self._on_step)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    @property
    def opacity(self) -> float:
        return self._opacity

    def set_revealed(self, revealed: bool, *, instant: bool = False) -> None:
        target = 1.0 if revealed else 0.0
        if target == self._target and (not instant or self._opacity == target):
            return
        self._target = target
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not revealed)
        if not revealed:
            self._hovered = False
        self._anim.stop()
        if instant:
            self._opacity = target
            self.update()
            return
        self._start_opacity = self._opacity
        self._anim.start()

    def _on_step(self, progress: float) -> None:
        self._opacity = self._start_opacity + (self._target - self._start_opacity) * progress
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._target > 0.0:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._target > 0.0 and self.rect().contains(event.pos()):
            event.accept()
            self._on_close()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        if self._opacity <= 0.01:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setOpacity(self._opacity)
        body = QRectF(self.rect()).adjusted(2.0, 2.0, -2.0, -2.0)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 32))
        painter.drawEllipse(body.adjusted(-1.0, -0.5, 1.0, 1.5))

        if self._hovered:
            fill = QColor(68, 24, 30, 238)
            border = QColor(248, 113, 113, 190)
            glyph = QColor("#FECACA")
        else:
            fill = QColor(17, 19, 26, 232)
            border = QColor(255, 255, 255, 42)
            glyph = QColor("#A1A1AA")

        painter.setPen(QPen(border, 1.0))
        painter.setBrush(fill)
        painter.drawEllipse(body)

        c = body.center()
        arm = 3.2
        painter.setPen(QPen(glyph, 1.35, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(c.x() - arm, c.y() - arm), QPointF(c.x() + arm, c.y() + arm))
        painter.drawLine(QPointF(c.x() + arm, c.y() - arm), QPointF(c.x() - arm, c.y() + arm))


class MessageCard(QWidget):
    def __init__(self, accent: str):
        super().__init__()
        self.accent = QColor(accent)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bounds = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(255, 255, 255, 12), 1))
        painter.setBrush(QColor("#171A22"))
        painter.drawRoundedRect(bounds, 10, 10)
        painter.setPen(Qt.NoPen)
        painter.setBrush(tinted(self.accent, 0.88))
        painter.drawRoundedRect(QRectF(5, 8, 2.5, self.height() - 16), 1.25, 1.25)


def _text_label(text: str, size: int, color: str, *, bold: bool = False) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    font = QFont(FONT)
    font.setPixelSize(size)
    font.setWeight(QFont.DemiBold if bold else QFont.Normal)
    label.setFont(font)
    label.setStyleSheet(f"color: {color};")
    return label


def _preview(label: QLabel, text: str) -> None:
    short = " ".join(text.split())
    shown = label.fontMetrics().elidedText(short, Qt.ElideRight, 301)
    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    label.setText(shown)
    if shown != short:
        label.setToolTip(f"<span>{escape(short)}</span>")


class HudWindow(QWidget):
    closed = pyqtSignal()

    def __init__(self, watcher: BusWatcher):
        flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        super().__init__(flags=flags)
        self.setWindowTitle("Agent Bus HUD")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self._watcher = watcher
        self._history: tuple[Message, ...] = ()
        self._expanded = False
        self._press_at: QPoint | None = None
        self._origin = QPoint()
        self._dragging = False
        self._live_states = dict.fromkeys(BRAND_LABELS, "offline")
        self._working_preview = QTimer(self)
        self._working_preview.setSingleShot(True)
        self._working_preview.timeout.connect(self._refresh_states)
        self._breath_clock = QElapsedTimer()
        self._breath_timer = QTimer(self)
        self._breath_timer.setTimerType(Qt.PreciseTimer)
        self._breath_timer.setInterval(16)
        self._breath_timer.timeout.connect(self._advance_breath)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SHADOW_MARGIN, SHADOW_MARGIN, SHADOW_MARGIN, SHADOW_MARGIN)
        layout.setSpacing(6)
        self._header = QWidget(self)
        header = QVBoxLayout(self._header)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(TAG_GAP)
        strip = QWidget(self._header)
        tags = QHBoxLayout(strip)
        tags.setContentsMargins(0, 0, 0, 0)
        self.status_tags = {role: StatusTag(name, strip) for role, name in BRAND_NAMES.items()}
        self.close_button = HoverCloseButton(self.close, strip)
        tags.addWidget(self.status_tags["antigravity"])
        tags.addStretch()
        tags.addWidget(self.close_button)
        tags.addStretch()
        tags.addWidget(self.status_tags["codex"])
        header.addWidget(strip)

        self.capsule = QWidget(self._header)
        self.capsule.setFixedHeight(CAPSULE_HEIGHT)
        top = QHBoxLayout(self.capsule)
        top.setContentsMargins(5, 0, 5, 0)
        top.setSpacing(0)
        self.badges = {
            role: AgentBadge(role, self.capsule) for role in BRAND_LABELS
        }
        self.track = FlightTrackWidget(self.capsule)
        self.track.arrived.connect(self._pulse_recipient)
        self.track.frame_changed.connect(self._refresh_activity)
        top.addWidget(self.badges["antigravity"])
        top.addWidget(self.track, 1)
        top.addWidget(self.badges["codex"])
        header.addWidget(self.capsule)
        layout.addWidget(self._header)
        self.drawer = self._build_drawer()
        self.drawer.hide()
        layout.addWidget(self.drawer, 1)
        self.setFixedSize(WIDTH, COLLAPSED_HEIGHT)
        screen = QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.move(area.left() + (area.width() - WIDTH) // 2, area.top() + 14 - SHADOW_MARGIN)

        self._draw_history()
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(250)
        self._poll_timer.timeout.connect(self.poll_bus)
        self.poll_bus()
        self._poll_timer.start()

    def _build_drawer(self) -> QFrame:
        drawer = QFrame(self)
        drawer.setObjectName("drawer")
        drawer.setStyleSheet("""
            QFrame#drawer { background: transparent; border: none; }
            QScrollArea#messageScroll { background: transparent; border: none; }
            QWidget#messageViewport, QWidget#messageList { background: transparent; }
            QScrollBar:vertical { width: 5px; background: transparent; margin: 0; }
            QScrollBar::handle:vertical { background: #383A43; border-radius: 2px; min-height: 18px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
            QLabel#messageCount {
                border: 1px solid rgba(255,255,255,16); border-radius: 9px;
                background: rgba(255,255,255,9); color: #B0B2BE;
            }
            QPushButton {
                padding: 0 9px; border: 1px solid rgba(255,255,255,22); border-radius: 12px;
                background: transparent; color: #D4D4D8; font: 11px 'Segoe UI';
            }
            QPushButton:hover { background: rgba(255,255,255,13); color: #FAFAFA; }
            QPushButton:focus { border-color: rgba(255,255,255,81); }
            QPushButton#drawerClose { padding: 0; border-radius: 11px; font: 15px 'Segoe UI'; }
        """)
        layout = QVBoxLayout(drawer)
        layout.setContentsMargins(11, 10, 11, 10)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.setSpacing(7)
        header.addWidget(_text_label("Gemini ↔ GPT", 14, "#F4F4F5", bold=True))
        header.addStretch()
        self._count = _text_label("", 11, "#B0B2BE")
        self._count.setObjectName("messageCount")
        self._count.setAlignment(Qt.AlignCenter)
        self._count.setFixedSize(41, 19)
        header.addWidget(self._count)
        close = QPushButton("×", drawer)
        close.setObjectName("drawerClose")
        close.setFixedSize(23, 23)
        close.setToolTip("收起消息")
        close.setAccessibleName("收起消息")
        close.clicked.connect(lambda: self.set_expanded(False))
        header.addWidget(close)
        layout.addLayout(header)

        self._scroll = QScrollArea(drawer)
        self._scroll.setObjectName("messageScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.viewport().setObjectName("messageViewport")
        self._scroll.viewport().setAutoFillBackground(False)
        layout.addWidget(self._scroll, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        agy = QPushButton("✈ Gemini → GPT", drawer)
        cdx = QPushButton("✈ GPT → Gemini", drawer)
        agy.setFixedHeight(25)
        cdx.setFixedHeight(25)
        agy.clicked.connect(lambda: self.simulate("antigravity"))
        cdx.clicked.connect(lambda: self.simulate("codex"))
        buttons.addWidget(agy, 1)
        buttons.addWidget(cdx, 1)
        layout.addLayout(buttons)
        return drawer

    def poll_bus(self) -> None:
        snapshot = self._watcher.poll()
        self._live_states = snapshot.states
        self._refresh_states()
        if snapshot.history != self._history:
            self._history = snapshot.history
            self._draw_history()
            self.track.set_recent_subject(self._history[0].subject if self._history else "")
        for message in snapshot.new_messages:
            self.track.enqueue(message)

    def preview_working(self) -> None:
        self._working_preview.start(3600)
        self._refresh_states()

    def _refresh_states(self) -> None:
        preview = self._working_preview.isActive()
        for role, live_state in self._live_states.items():
            state = "working" if preview else live_state
            if self.badges[role].state != state:
                self.badges[role].set_state(state)
                self.status_tags[role].set_state(state)

        working = any(badge.state == "working" for badge in self.badges.values())
        if working and not self._breath_timer.isActive():
            self._breath_clock.start()
            self._breath_timer.start()
        elif not working:
            self._breath_timer.stop()

    def _advance_breath(self) -> None:
        phase = math.tau * (self._breath_clock.elapsed() % BREATH_PERIOD_MS) / BREATH_PERIOD_MS
        intensity = 0.5 - 0.5 * math.cos(phase)
        for role, badge in self.badges.items():
            if badge.state == "working":
                badge.set_breath(intensity)
                self.status_tags[role].set_breath(intensity)

    def _draw_history(self) -> None:
        self._count.setText(f"{len(self._history)} / {HISTORY_LIMIT}")
        position = self._scroll.verticalScrollBar().value()
        body = QWidget()
        body.setObjectName("messageList")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 5, 0)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignTop)
        if not self._history:
            empty = _text_label("等待第一条消息", 12, "#A1A1AA")
            empty.setAlignment(Qt.AlignCenter)
            layout.addStretch(1)
            layout.addWidget(empty)
            layout.addStretch(1)
        for message in self._history:
            layout.addWidget(self._message_row(message))
        self._scroll.setWidget(body)
        body.setAutoFillBackground(False)
        self._scroll.verticalScrollBar().setValue(position)

    def _message_row(self, message: Message) -> MessageCard:
        color = ACCENTS[message.sender]
        row = MessageCard(color)
        layout = QVBoxLayout(row)
        layout.setContentsMargins(14, 6, 8, 6)
        layout.setSpacing(1)
        route = f"{BRAND_LABELS[message.sender]} → {BRAND_LABELS[message.recipient]}"
        project = PureWindowsPath(message.project_dir).name or message.project_dir
        try:
            stamp = datetime.fromisoformat(message.created_at).astimezone().strftime("%m-%d %H:%M:%S")
        except (ValueError, OSError, OverflowError):
            stamp = message.created_at
        meta = _text_label("", 11, "#ADAEB8")
        _preview(meta, f"{route}  ·  {stamp}  ·  {project}  ·  #{message.id}")
        title = _text_label("", 13, "#F4F4F5", bold=True)
        _preview(title, message.subject or "无主题")
        preview = _text_label("", 11, "#B4B4BF")
        _preview(preview, message.content)
        for label in (meta, title, preview):
            layout.addWidget(label)
        return row

    def simulate(self, sender: str) -> None:
        recipient = "codex" if sender == "antigravity" else "antigravity"
        subject = f"模拟 {BRAND_LABELS[sender]} → {BRAND_LABELS[recipient]}"
        self.track.enqueue(Message(
            -1, "demo", "", sender, recipient, "demo", subject, "", datetime.now().isoformat(),
        ))

    def _pulse_recipient(self, recipient: str) -> None:
        self.badges[recipient].pulse()

    def _refresh_activity(self) -> None:
        flight = self.track.active_message
        intensity = math.sin(math.pi * self.track.progress) if flight else 0.0
        for role, badge in self.badges.items():
            badge.set_activity(intensity if flight and role == flight.sender else intensity * 0.45)
        self.update(self._capsule_bounds())

    def _capsule_bounds(self) -> QRect:
        return self.capsule.geometry().translated(self._header.pos())

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        self.drawer.setVisible(expanded)
        self.setFixedHeight(EXPANDED_HEIGHT if expanded else COLLAPSED_HEIGHT)
        self.update()

    def toggle_topmost(self, enabled: bool) -> None:
        position = self.pos()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, enabled)
        self.move(position)
        self.show()

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu { background: #13151C; color: #F4F4F5; border: 1px solid #33353D; padding: 4px; }
            QMenu::item { padding: 5px 18px 5px 23px; }
            QMenu::item:selected { background: #292C35; }
            QMenu::separator { height: 1px; background: #33353D; margin: 3px 6px; }
        """)
        menu.addAction("模拟 Gemini → GPT", lambda: self.simulate("antigravity"))
        menu.addAction("模拟 GPT → Gemini", lambda: self.simulate("codex"))
        menu.addAction("预览工作状态", self.preview_working)
        menu.addSeparator()
        topmost = menu.addAction("置顶")
        topmost.setCheckable(True)
        topmost.setChecked(bool(self.windowFlags() & Qt.WindowStaysOnTopHint))
        topmost.triggered.connect(self.toggle_topmost)
        menu.addAction("收起消息" if self._expanded else "展开消息", lambda: self.set_expanded(not self._expanded))
        menu.addSeparator()
        menu.addAction("退出", self.close)
        menu.exec_(event.globalPos())
        menu.deleteLater()

    def closeEvent(self, event) -> None:
        self._poll_timer.stop()
        self._breath_timer.stop()
        self._working_preview.stop()
        self.track._timer.stop()
        super().closeEvent(event)
        self.closed.emit()

    def enterEvent(self, event) -> None:
        self.close_button.set_revealed(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._press_at is None:
            self.close_button.set_revealed(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        header_area = self._header.geometry().adjusted(-SHADOW_MARGIN, -2, SHADOW_MARGIN, 3)
        if event.button() == Qt.LeftButton and header_area.contains(event.pos()):
            self._press_at = event.globalPos()
            self._origin = self.pos()
            self._dragging = False
            event.accept()
            return
        super().mousePressEvent(event)

    def _move_from_press(self, global_pos: QPoint) -> None:
        delta = global_pos - self._press_at
        self._dragging = self._dragging or QPoint.dotProduct(delta, delta) > 25
        if self._dragging:
            self.move(self._origin + delta)

    def mouseMoveEvent(self, event) -> None:
        if self._press_at is not None:
            self._move_from_press(event.globalPos())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._press_at is not None:
            self._move_from_press(event.globalPos())
            if not self._dragging:
                self.set_expanded(not self._expanded)
            self._press_at = None
            if not self.rect().contains(event.pos()):
                self.close_button.set_revealed(False)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        capsule = QRectF(self._capsule_bounds()).adjusted(0.5, 0.5, -0.5, -0.5)
        fill = QLinearGradient(capsule.topLeft(), capsule.bottomLeft())
        fill.setColorAt(0, QColor(12, 13, 17, 240))
        fill.setColorAt(1, QColor(19, 21, 28, 240))
        self._paint_panel(painter, capsule, 24, QBrush(fill), 28)
        self._paint_capsule_rim(painter, capsule)
        if self._expanded:
            drawer = QRectF(self.drawer.geometry()).adjusted(0.5, 0.5, -0.5, -0.5)
            self._paint_panel(painter, drawer, 16, QBrush(QColor(16, 18, 24, 247)), 22)

    def _paint_capsule_rim(self, painter: QPainter, rect: QRectF) -> None:
        line = QPainterPath()
        line.addRoundedRect(rect.adjusted(1, 1, -1, -1), 23, 23)
        highlight = QLinearGradient(rect.topLeft(), rect.topRight())
        highlight.setColorAt(0, QColor(255, 255, 255, 0))
        highlight.setColorAt(0.46, QColor(255, 255, 255, 22))
        highlight.setColorAt(1, QColor(255, 255, 255, 0))
        painter.save()
        painter.setClipRect(QRectF(rect.left(), rect.top(), rect.width(), 10))
        painter.setPen(QPen(QBrush(highlight), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(line)
        painter.restore()

        flight = self.track.active_message
        if flight is not None:
            t = self.track.progress
            position = t if flight.sender == "antigravity" else 1.0 - t
            color = QColor(ACCENTS[flight.sender])
            x = rect.left() + rect.width() * (0.15 + 0.7 * position)
            glow = QRadialGradient(QPointF(x, rect.top() + 6), rect.width() * 0.34)
            glow.setColorAt(0, tinted(color, 0.43 * math.sin(math.pi * t)))
            glow.setColorAt(1, tinted(color, 0))
            painter.setPen(QPen(QBrush(glow), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect, 24, 24)

    @staticmethod
    def _paint_panel(painter: QPainter, rect: QRectF, radius: int, fill: QBrush, border_alpha: int) -> None:
        painter.setPen(Qt.NoPen)
        for spread, alpha in ((9, 5), (7, 8), (5, 13), (3, 18), (1, 22)):
            shadow = rect.adjusted(-spread, -spread, spread, spread).translated(0, 0.8)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(shadow, radius + spread, radius + spread)
        painter.setBrush(fill)
        painter.setPen(QPen(QColor(255, 255, 255, border_alpha), 1))
        painter.drawRoundedRect(rect, radius, radius)
