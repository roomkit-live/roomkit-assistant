"""Web result headlines. Tap a result to read its summary inside the card."""

from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.rows import RowPanel
from roomkit_assistant.cards.schema import Row


class SearchButton(RowPanel):
    header_icon = "magnifying-glass"
    color = "#9ddfff"

    def draw_row(self, c: Canvas, item: Row, y: float, index: int) -> None:
        c.text(f"{index + 1:02}", 0.06, y, 0.078, 0.9, self.color, bold=True)
        c.text(item.label, 0.15, y - 0.04 if item.value else y, 0.73, 1, bold=True)
        if item.value:
            c.text(item.value, 0.15, y + 0.052, 0.73, 0.82, MUTED)
        c.icon("chevron-right", 0.924, y, 0.9, MUTED)
