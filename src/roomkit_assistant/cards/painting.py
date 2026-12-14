"""Scalable drawing helpers for the small, wide and off-centre card layouts."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter

from roomkit_assistant.icons import svg_icon

MUTED = "#c4d1e9"


class Canvas:
    def __init__(self, painter: QPainter, width: int, height: int) -> None:
        self.p = painter
        self.w = width
        self.h = height
        self.unit = max(10.0, min(width * 0.037, height * 0.079))

    def text(
        self,
        text: str,
        x: float,
        y: float,
        width: float,
        scale: float = 1,
        color: str = "#ffffff",
        *,
        align: Qt.AlignmentFlag = Qt.AlignLeft,
        bold: bool = False,
    ) -> None:
        """A single line centred vertically on y, elided to its allocated width."""
        font = QFont()
        font.setWeight(QFont.DemiBold if bold else QFont.Medium)
        font.setPixelSize(max(9, round(self.unit * scale)))
        self.p.setFont(font)
        self.p.setPen(QColor(color))
        box = QRectF(
            x * self.w, y * self.h - self.unit * scale, width * self.w, 2 * self.unit * scale
        )
        line = self.p.fontMetrics().elidedText(text, Qt.ElideRight, max(0, round(box.width())))
        self.p.drawText(box, align | Qt.AlignVCenter | Qt.TextSingleLine, line)

    def paragraph(
        self,
        text: str,
        top: float,
        bottom: float,
        scale: float = 1.15,
        color: str = "#ffffff",
        *,
        center: bool = False,
    ) -> None:
        """Fit a paragraph to the available space, including unbroken words."""
        box = QRectF(self.w * 0.06, top * self.h, self.w * 0.88, (bottom - top) * self.h)
        flags = (Qt.AlignHCenter if center else Qt.AlignLeft) | Qt.AlignVCenter | Qt.TextWordWrap
        font = QFont()
        font.setWeight(QFont.Medium)
        size = round(scale * self.unit)
        while True:
            font.setPixelSize(size)
            self.p.setFont(font)
            bounds = self.p.boundingRect(box, flags, text)
            if bounds.width() > box.width():
                flags |= Qt.TextWrapAnywhere
                bounds = self.p.boundingRect(box, flags, text)
            if bounds.height() <= box.height() or size <= 10:
                break
            size -= 1
        self.p.setPen(QColor(color))
        if bounds.height() > box.height():
            # Keep all lines that fit, including on compact side previews.
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if self.p.boundingRect(box, flags, text[:mid] + "…").height() <= box.height():
                    lo = mid
                else:
                    hi = mid - 1
            text = text[:lo] + "…"
        self.p.drawText(box, flags, text)

    def icon(self, name: str, x: float, y: float, scale: float, color: str) -> None:
        side = max(10, round(scale * self.unit))
        svg_icon(name, color, side).paint(
            self.p, round(x * self.w - side / 2), round(y * self.h - side / 2), side, side
        )

    def rule(self, y: float, x: float = 0.055, width: float = 0.89) -> None:
        self.p.fillRect(QRectF(x * self.w, y * self.h, width * self.w, 1), QColor("#28ffffff"))
