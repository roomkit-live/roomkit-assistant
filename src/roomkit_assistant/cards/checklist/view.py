"""Project the local list and send touch gestures back to its owner."""

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPen

from roomkit_assistant.cards.checklist.model import ManagedChecklist
from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.rows import RowPanel
from roomkit_assistant.cards.schema import Row, Rows


class ChecklistButton(RowPanel):
    toggled = Signal(str)
    header_icon = "checklist"
    color = "#9cf1d9"
    tint = "#2c616c"
    lifetime = 1800
    checked: set[int]

    def display(self, data: Rows) -> None:
        same_list = self.data is not None and self.data.title == data.title
        page = self.page if same_list else 0
        self.private = isinstance(data, ManagedChecklist)
        if isinstance(data, ManagedChecklist):
            self.checked = set(data.checked)
            if data.focus is not None:
                page = data.focus // len(self.rows)
        else:
            # Display-only lists from older tool packages can include duplicate rows.
            previous = [self.data.items[i] for i in self.checked] if same_list else []
            self.checked = set()
            for index, item in enumerate(data.items):
                if same_list and item not in self.data.items:
                    page = index // len(self.rows)
                if item in previous:
                    self.checked.add(index)
                    previous.remove(item)
        super().display(data)
        self.page = min(page, self.pages() - 1)
        self.present(self.current)

    def item_status(self) -> list[dict]:
        """Read every page from the same state as the touch controls."""
        return [
            {"label": row.label, "checked": i in self.checked}
            for i, row in enumerate(self.data.items)
        ]

    def select_row(self, index: int) -> None:
        if isinstance(self.data, ManagedChecklist):
            self.toggled.emit(self.data.items[index].label)
        else:
            self.checked.symmetric_difference_update({index})

    def row_name(self, index: int) -> str:
        return ("Checked. " if index in self.checked else "Unchecked. ") + super().row_name(index)

    def heading(self) -> str:
        return f"{len(self.checked)}/{len(self.data.items)}   {self.data.title}"

    def draw_row(self, c: Canvas, item: Row, y: float, index: int) -> None:
        done = index in self.checked
        size = c.unit * 1.18
        box = QRectF(c.w * 0.082 - size / 2, y * c.h - size / 2, size, size)
        c.p.setPen(QPen(QColor(self.color), 1.6))
        c.p.setBrush(QColor(self.color) if done else Qt.NoBrush)
        c.p.drawRoundedRect(box, size / 3, size / 3)
        if done:
            c.icon("check", 0.082, y, 1, "#172c41")
        extra = " · ".join(filter(None, (item.value, item.detail)))
        c.text(
            item.label,
            0.14,
            y - 0.04 if extra else y,
            0.8,
            1.06,
            MUTED if done else "#ffffff",
            bold=not done,
        )
        if extra:
            c.text(extra, 0.14, y + 0.052, 0.8, 0.84, MUTED)
