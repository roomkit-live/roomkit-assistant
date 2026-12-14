"""A travel estimate and both endpoints."""

from PySide6.QtCore import QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPen
from PySide6.QtWidgets import QPushButton, QWidget

from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.cards.route.estimate import RouteEstimate
from roomkit_assistant.cards.route.model import Route


class RouteButton(Panel):
    header_icon = "route"
    color = "#b8defc"
    data: Route
    private = True

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.credit = self._link("© OpenStreetMap contributors", "copyright")
        self.feedback = self._link("Fix the map", "fixthemap")

    def _link(self, text: str, page: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setCursor(Qt.PointingHandCursor)
        button.setFocusPolicy(Qt.NoFocus)
        button.setStyleSheet(
            "QPushButton { color: #bdd1e5; background: transparent; border: none; padding: 0; }"
            "QPushButton:hover { color: white; text-decoration: underline; }"
        )
        # Only these fixed attribution links can be opened, never provider data.
        button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://www.openstreetmap.org/" + page))
        )
        return button

    def present(self, current: bool) -> None:
        super().present(current)
        for link in (self.credit, self.feedback):
            link.setVisible(isinstance(self.data, RouteEstimate))
            link.setAttribute(Qt.WA_TransparentForMouseEvents, not current)

    def _layout(self) -> None:
        super()._layout()
        w, h = self.width(), self.height()
        for link, x, width in ((self.credit, 0.04, 0.61), (self.feedback, 0.66, 0.30)):
            link.setGeometry(round(w * x), round(h * 0.84), round(w * width), round(h * 0.14))
            font = link.font()
            font.setPixelSize(max(8, min(round(w * 0.032), round(h * 0.06))))
            link.setFont(font)

    def heading(self) -> str:
        return self.data.source or "Route"

    def summary(self) -> str:
        return ". ".join(
            (self.data.origin, self.data.destination, self.data.value, self.data.detail)
        )

    def draw(self, c: Canvas) -> None:
        direct = isinstance(self.data, RouteEstimate)
        top, bottom = (0.61, 0.75) if direct else (0.725, 0.856)
        c.text(self.data.value, 0.06, 0.315 if direct else 0.39, 0.88, 1.93, bold=True)
        c.text(self.data.detail, 0.06, 0.46 if direct else 0.56, 0.88, 0.94, MUTED)
        c.p.setPen(QPen(QColor(self.color), 1.8))
        x = 0.077 * c.w
        c.p.drawLine(QPointF(x, top * c.h), QPointF(x, bottom * c.h))
        for y, place in ((top, self.data.origin), (bottom, self.data.destination)):
            c.p.setPen(QPen(QColor(self.color), 1.8))
            c.p.setBrush(QColor("#263658" if y == top else self.color))
            c.p.drawEllipse(QPointF(x, y * c.h), c.unit * 0.24, c.unit * 0.24)
            c.text(place, 0.122, y, 0.82)
