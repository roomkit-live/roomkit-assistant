"""Hands-free reading with page controls for each instruction."""

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor

from roomkit_assistant.cards.painting import Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.cards.recipe.model import Recipe


class RecipeButton(Panel):
    header_icon = "recipe"
    color = "#ffdcac"
    tint = "#69516b"
    lifetime = 1800
    data: Recipe

    def pages(self) -> int:
        return len(self.data.steps)

    def summary(self) -> str:
        return self.data.steps[self.page]

    def draw(self, c: Canvas) -> None:
        c.rule(0.25)
        c.paragraph(self.summary(), 0.29, 0.82, 1.34)
        width = c.w * 0.88 / self.pages()
        for i in range(self.pages()):
            c.p.fillRect(
                QRectF(0.06 * c.w + i * width, 0.884 * c.h, width - 3, max(3, c.h * 0.018)),
                QColor(self.color if i <= self.page else "#36ffffff"),
            )
