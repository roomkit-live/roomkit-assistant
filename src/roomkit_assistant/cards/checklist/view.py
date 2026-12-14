"""Temporary check marks belong to the local display, never to an external list."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPen

from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.rows import RowPanel
from roomkit_assistant.cards.schema import Row, Rows


class ChecklistButton(RowPanel):
    header_icon = "checklist"
    color = "#9cf1d9"
    tint = "#2c616c"
    lifetime = 1800
    checked: set[int]

    def display(self, data: Rows) -> None:
        # Identical items can occur twice. Preserve the checked count on reordering.
        previous = []
        if self.data is not None and self.data.title == data.title:
            previous = [self.data.items[i] for i in self.checked]
        self.checked = set()
        for index, item in enumerate(data.items):
            if item in previous:
                self.checked.add(index)
                previous.remove(item)
        super().display(data)

    def select_row(self, index: int) -> None:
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
