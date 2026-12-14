"""A travel estimate and both endpoints."""

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QPen

from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.cards.route.model import Route


class RouteButton(Panel):
    header_icon = "route"
    color = "#b8defc"
    data: Route
    private = True

    def heading(self) -> str:
        return self.data.source or "Route"

    def summary(self) -> str:
        return ". ".join(
            (self.data.origin, self.data.destination, self.data.value, self.data.detail)
        )

    def draw(self, c: Canvas) -> None:
        c.text(self.data.value, 0.06, 0.39, 0.88, 1.93, bold=True)
        c.text(self.data.detail, 0.06, 0.56, 0.88, 0.94, MUTED)
        c.p.setPen(QPen(QColor(self.color), 1.8))
        x = 0.077 * c.w
        c.p.drawLine(QPointF(x, 0.75 * c.h), QPointF(x, 0.832 * c.h))
        for y, place in ((0.725, self.data.origin), (0.856, self.data.destination)):
            c.p.setPen(QPen(QColor(self.color), 1.8))
            c.p.setBrush(QColor("#263658" if y < 0.8 else self.color))
            c.p.drawEllipse(QPointF(x, y * c.h), c.unit * 0.24, c.unit * 0.24)
            c.text(place, 0.122, y, 0.82)
