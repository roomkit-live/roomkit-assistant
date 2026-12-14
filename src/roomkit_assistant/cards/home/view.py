"""States reported by a home integration, with no implied switches."""

from roomkit_assistant.cards.painting import Canvas
from roomkit_assistant.cards.rows import RowPanel
from roomkit_assistant.cards.schema import Row


class HomeButton(RowPanel):
    header_icon = "house"
    tint = "#285e68"
    color = "#9aefdc"
    private = True
    empty = "No matching devices"
    lifetime = 90

    def draw_row(self, c: Canvas, item: Row, y: float, index: int) -> None:
        self.label(c, item, 0.06, y, 0.64)
        self.badge(c, item.value, y)
