"""Small weather symbols, drawn in a 32-unit square at either forecast size."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF

from roomkit_assistant.cards.weather.model import Sky


def _sun(p: QPainter, x: int, y: int, size: float) -> None:
    p.save()
    p.translate(x, y)
    p.scale(size, size)
    yellow = QColor("#ffdb80")
    p.setPen(QPen(yellow, 2, Qt.SolidLine, Qt.RoundCap))
    for _ in range(8):
        p.drawLine(0, 11, 0, 14)
        p.rotate(45)
    p.setBrush(yellow)
    p.setPen(Qt.NoPen)
    p.drawEllipse(QPointF(0, 0), 8, 8)
    p.restore()


def sky(p: QPainter, icon: Sky, x: float, y: float, side: float) -> None:
    p.save()
    p.translate(x - side / 2, y - side / 2)
    p.scale(side / 32, side / 32)
    p.setPen(Qt.NoPen)
    if icon == "sun":
        _sun(p, 16, 16, 1)
    elif icon == "moon":
        p.setBrush(QColor("#ffedbd"))
        p.drawChord(QRectF(3, 3, 26, 26), 117 * 16, 220 * 16)
        p.drawEllipse(QPointF(23, 8), 1.6, 1.6)
    elif icon == "fog":
        p.setPen(QPen(QColor("#cce5f8"), 2.8, Qt.SolidLine, Qt.RoundCap))
        for i in range(4):
            start = 3 + 4 * (i % 2)
            p.drawLine(start, 7 + i * 6, start + 21, 7 + i * 6)
    else:
        if icon == "partly_cloudy":
            _sun(p, 22, 10, 0.67)
            p.translate(-2, 3)
        elif icon == "cloud":
            p.translate(0, 2)
        p.setBrush(QColor("#d8edff" if icon != "storm" else "#adc4e2"))
        p.drawRoundedRect(QRectF(2, 11, 28, 12), 6, 6)
        p.drawEllipse(QPointF(16, 13), 8, 8)
        if icon == "rain":
            p.setPen(QPen(QColor("#86dafe"), 2.5, Qt.SolidLine, Qt.RoundCap))
            for pos in (10, 17, 24):
                p.drawLine(pos, 25, pos - 2, 29)
        elif icon == "snow":
            for pos in (9, 16, 23):
                p.drawEllipse(QPointF(pos, 27), 1.7, 1.7)
        elif icon == "storm":
            p.setBrush(QColor("#ffda77"))
            p.drawPolygon(
                QPolygonF(
                    [
                        QPointF(x, y)
                        for x, y in (
                            (16, 16),
                            (11, 25),
                            (16, 25),
                            (14, 32),
                            (22, 21),
                            (17, 21),
                            (20, 16),
                        )
                    ]
                )
            )
    p.restore()
