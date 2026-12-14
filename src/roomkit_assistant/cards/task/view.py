"""The task preview and its single contextual action."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QWidget

from roomkit_assistant.cards.base import CardButton
from roomkit_assistant.cards.task.model import TaskCard


class TaskButton(CardButton):
    """A selectable preview, with a separate action only on the current card."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.card: TaskCard
        self.current = False
        self.setCursor(Qt.PointingHandCursor)
        self.action = QPushButton(self)
        self.action.setStyleSheet(
            "QPushButton { background: #20ffffff; color: white; border: 1px solid #38ffffff;"
            "border-radius: 14px; padding: 0; }"
            "QPushButton:hover { background: #40ffffff; }"
            "QPushButton:focus { border-color: white; }"
        )

    def set_card(self, card: TaskCard) -> None:
        self.card = card
        self.color = card.color
        self.priority = card.request is not None
        self.present(self.current)

    def present(self, current: bool) -> None:
        super().present(current)
        card = self.card
        self.setAccessibleName(f"{card.label}. {card.title}. {card.summary}. {card.link}")
        self.action.setText("Stop" if card.can_stop else "Hide")
        self.action.setAccessibleName(f"{self.action.text()} task. {card.title}")
        self.action.setVisible(current and (card.can_stop or card.finished))
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802
        w, h = self.width(), self.height()
        font = QFont()
        font.setPixelSize(max(13, round(min(h * 0.073, w * 0.034))))
        self.action.setFont(font)
        width = max(70, round(w * 0.19))
        height = max(30, round(h * 0.165))
        self.action.setGeometry(
            round(w * 0.94) - width, round(h * 0.83 - height / 2), width, height
        )

    def paintEvent(self, event) -> None:  # noqa: N802
        card = self.card
        color = card.color
        w, h = self.width(), self.height()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        fill = QLinearGradient(rect.topLeft(), rect.bottomRight())
        fill.setColorAt(0, QColor("#f33e4874"))
        fill.setColorAt(1, QColor("#f2171f42"))
        p.setBrush(fill)
        border = "#99ffffff" if self.current or self.underMouse() else "#44ffffff"
        p.setPen(QPen(Qt.white, 2) if self.hasFocus() else QPen(QColor(border), 1))
        radius = min(w * 0.07, h * 0.14)
        p.drawRoundedRect(rect, radius, radius)
        pad = w * 0.06
        size = max(12, min(h * 0.081, w * 0.04))

        def line(
            text: str,
            y: float,
            pixels: float,
            ink: str,
            *,
            bold: bool = False,
            left: float = pad,
            right: float = w - pad,
            align=Qt.AlignLeft,
        ) -> None:
            font = QFont()
            font.setPixelSize(round(pixels))
            if bold:
                font.setWeight(QFont.DemiBold)
            p.setFont(font)
            p.setPen(QColor(ink))
            area = QRectF(left, h * y - pixels, right - left, pixels * 2)
            label = p.fontMetrics().elidedText(text, Qt.ElideRight, round(area.width()))
            p.drawText(area, align | Qt.AlignVCenter | Qt.TextSingleLine, label)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(pad + size * 0.27, h * 0.16), size * 0.25, size * 0.25)
        line(card.label, 0.16, size, color, bold=True, left=pad + size, right=w * 0.55)
        line(card.source, 0.16, size * 0.95, "#d8dcf1", left=w * 0.56, align=Qt.AlignRight)
        line(card.title, 0.405, size * 1.52, "#ffffff", bold=True)
        line(card.summary, 0.59, size, "#e2e6fc")
        line(f"{card.link}  ›", 0.83, size, color, bold=True)
        p.end()
