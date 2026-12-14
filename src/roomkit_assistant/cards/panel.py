"""Shared frame and local page controls. A horizontal swipe always changes cards."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QWidget

from roomkit_assistant.cards.base import CardButton
from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.icons import svg_icon


class Panel(CardButton):
    dismissed = Signal()
    interacted = Signal()
    header_icon = "information-circle"
    tint = "#384d77"
    lifetime = 180
    private = False
    data: Any = None
    page = 0

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.dismiss = self._key("x-mark", "Dismiss card")
        self.dismiss.clicked.connect(self.dismissed)
        self.back = self._key("chevron-left", "Previous page")
        self.forward = self._key("chevron-right", "Next page")
        self.back.clicked.connect(lambda: self.turn(-1))
        self.forward.clicked.connect(lambda: self.turn(1))
        self.activated.connect(self.activate)

    def _key(self, icon: str, name: str) -> QPushButton:
        button = QPushButton(self)
        button.setIcon(svg_icon(icon, size=36))
        button.setAccessibleName(name)
        button.setToolTip(name)
        button.setCursor(Qt.PointingHandCursor)
        return button

    def display(self, data: Any) -> None:
        self.page = 0
        self.data = data
        self.present(self.current)

    def heading(self) -> str:
        return str(self.data.title)

    def summary(self) -> str:
        return ""

    def pages(self) -> int:
        return 1

    def turn(self, delta: int) -> None:
        if self.current and self.pages() > 1:
            self.page = (self.page + delta) % self.pages()
            self.interacted.emit()
            self.present(True)

    def activate(self) -> None:
        self.turn(1)

    def present(self, current: bool) -> None:
        super().present(current)
        self.setCursor(
            Qt.PointingHandCursor if not current or self.pages() > 1 else Qt.ArrowCursor
        )
        self.dismiss.setVisible(current)
        for button in (self.back, self.forward):
            button.setVisible(current and self.pages() > 1)
        self._layout()
        self.describe()

    def tick(self) -> None:
        """Refresh time-dependent content once a second while visible."""

    def describe(self) -> None:
        page = f"Page {self.page + 1} of {self.pages()}" if self.pages() > 1 else ""
        self.setAccessibleName(". ".join(filter(None, (self.heading(), page, self.summary()))))

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._layout()

    def _layout(self) -> None:
        w, h = self.width(), self.height()
        size = max(26, round(min(w * 0.103, h * 0.203)))
        for button, x in ((self.dismiss, 0.93), (self.back, 0.61), (self.forward, 0.805)):
            button.setGeometry(round(w * x - size / 2), round(h * 0.142 - size / 2), size, size)
            if button.property("diameter") == size:
                continue
            button.setProperty("diameter", size)
            button.setIconSize(QSize(round(size * 0.53), round(size * 0.53)))
            fill = "transparent" if button is self.dismiss else "#15ffffff"
            button.setStyleSheet(
                f"QPushButton {{ background: {fill}; padding: 0; border-radius: {size // 2}px;"
                "border: 1px solid transparent; } QPushButton:hover { background: #38ffffff; }"
                "QPushButton:focus { border-color: #a4e5ff; }"
            )

    def paintEvent(self, event) -> None:  # noqa: N802
        with QPainter(self) as painter:
            painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            gradient = QLinearGradient(box.topLeft(), box.bottomRight())
            gradient.setColorAt(0, QColor("#fa" + self.tint[1:]))
            gradient.setColorAt(1, QColor("#f516203e"))
            painter.setBrush(gradient)
            border = "#99ffffff" if self.current or self.underMouse() else "#44ffffff"
            painter.setPen(QPen(Qt.white, 2) if self.hasFocus() else QPen(QColor(border), 1))
            radius = min(self.width() * 0.07, self.height() * 0.14)
            painter.drawRoundedRect(box, radius, radius)
            c = Canvas(painter, self.width(), self.height())
            c.icon(self.header_icon, 0.076, 0.142, 1.32, self.color)
            pager = self.current and self.pages() > 1
            width = 0.42 if pager else 0.74 if self.current else 0.81
            c.text(self.heading(), 0.12, 0.142, width, 1.04, self.color, bold=True)
            if pager:
                c.text(
                    f"{self.page + 1}/{self.pages()}",
                    0.661,
                    0.142,
                    0.093,
                    0.78,
                    MUTED,
                    align=Qt.AlignHCenter,
                )
            self.draw(c)

    def draw(self, canvas: Canvas) -> None:
        raise NotImplementedError
