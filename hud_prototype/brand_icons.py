"""Scalable Gemini and OpenAI symbols for the agent badges."""

from PyQt5.QtCore import QPointF, Qt
from PyQt5.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QTransform


def _gemini_path() -> QPainterPath:
    quadrant = QPainterPath(QPointF(0, -1))
    quadrant.cubicTo(0.14, -0.35, 0.35, -0.14, 1, 0)
    star = QPainterPath()
    for degrees in range(0, 360, 90):
        star.connectPath(QTransform().rotate(degrees).map(quadrant))
    star.closeSubpath()
    return star


def _blossom_path() -> QPainterPath:
    # Six copies of the same contour and ribbon opening form an interleaved knot.
    start = QPointF(-7.62, -7.14)
    end = QTransform().rotate(60).map(start)
    rim = QPainterPath(start)
    rim.cubicTo(-7.07, -9.87, -4.67, -11.89, -1.80, -11.89)
    rim.cubicTo(-0.22, -11.89, 1.20, -11.28, end.x(), end.y())

    opening = QPainterPath(QPointF(-4.20, 0.81))
    opening.lineTo(-6.15, -0.33)
    opening.quadTo(-6.39, -0.47, -6.39, -0.76)
    opening.lineTo(-6.39, -5.99)
    opening.cubicTo(-6.39, -8.54, -4.44, -10.47, -1.80, -10.47)
    opening.cubicTo(-0.80, -10.47, 0.13, -10.13, 0.92, -9.54)
    opening.lineTo(-3.77, -6.83)
    opening.quadTo(-4.20, -6.58, -4.20, -6.09)
    opening.closeSubpath()

    blossom = QPainterPath()
    voids = QPainterPath()
    center = QPainterPath(QPointF(0, -3.23))
    for degrees in range(0, 360, 60):
        rotation = QTransform().rotate(degrees)
        blossom.connectPath(rotation.map(rim))
        voids.addPath(rotation.map(opening))
        if degrees:
            center.lineTo(rotation.map(QPointF(0, -3.23)))
    blossom.closeSubpath()
    center.closeSubpath()
    blossom.addPath(voids)
    blossom.addPath(center)
    blossom.setFillRule(Qt.OddEvenFill)
    return blossom


GEMINI_STAR = _gemini_path()
OPENAI_BLOSSOM = _blossom_path()


def draw_gemini(painter: QPainter, center: QPointF, diameter: float) -> None:
    radius = diameter / 2
    transform = QTransform().translate(center.x(), center.y()).scale(radius, radius)
    gradient = QLinearGradient(center + QPointF(-radius, -radius), center + QPointF(radius, radius))
    gradient.setColorAt(0.0, QColor("#4285F4"))
    gradient.setColorAt(0.52, QColor("#8B74F9"))
    gradient.setColorAt(1.0, QColor("#C084FC"))
    painter.fillPath(transform.map(GEMINI_STAR), gradient)


def draw_gpt(painter: QPainter, center: QPointF, diameter: float) -> None:
    scale = diameter / 24
    transform = QTransform().translate(center.x(), center.y()).scale(scale, scale)
    painter.fillPath(transform.map(OPENAI_BLOSSOM), QColor("#F4F4F5"))
