"""Read-only reminders, with due times on the right."""

from roomkit_assistant.cards.painting import Canvas
from roomkit_assistant.cards.rows import RowPanel
from roomkit_assistant.cards.schema import Row


class RemindersButton(RowPanel):
    header_icon = "bell"
    tint = "#655071"
    color = "#ffd4b7"
    private = True
    empty = "No reminders"

    def draw_row(self, c: Canvas, item: Row, y: float, index: int) -> None:
        c.icon("clock", 0.082, y, 1.15, self.color)
        self.label(c, item, 0.13, y, 0.64 if item.value else 0.94)
        if item.value:
            self.badge(c, item.value, y)
