"""Three touch targets per page. The centre card can open a row for detail."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QPushButton, QWidget

from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.cards.schema import Row, Rows


class RowPanel(Panel):
    data: Rows
    empty = "Nothing scheduled"
    expanded: int | None = None

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.rows = [QPushButton(self) for _ in range(3)]
        for i, button in enumerate(self.rows):
            button.setCursor(Qt.PointingHandCursor)
            button.setStyleSheet(
                "QPushButton { background: transparent; border: 1px solid transparent;"
                "border-radius: 10px; padding: 0; } QPushButton:hover { background: #12ffffff; }"
                "QPushButton:focus { border-color: #a4e5ff; }"
            )
            button.clicked.connect(lambda _=False, slot=i: self._choose(slot))

    def display(self, data: Rows) -> None:
        self.expanded = None
        super().display(data)

    def heading(self) -> str:
        return "  ·  ".join(filter(None, (self.data.title, self.data.source)))

    def pages(self) -> int:
        return max(1, (len(self.data.items) + 2) // 3)

    def turn(self, delta: int) -> None:
        self.expanded = None
        super().turn(delta)

    def activate(self) -> None:
        if self.expanded is not None:
            self._choose(0)
        else:
            super().activate()

    def _choose(self, slot: int) -> None:
        if self.current and self.isVisible():
            self.select_row(3 * self.page + slot)
            self.interacted.emit()
            self.present(True)

    def select_row(self, index: int) -> None:
        self.expanded = index if self.expanded is None else None

    def row_name(self, index: int) -> str:
        item = self.data.items[index]
        return ". ".join(filter(None, (item.label, item.value, item.detail)))

    def summary(self) -> str:
        return ". ".join(self.row_name(i) for i in range(len(self.data.items))) or self.empty

    def _layout(self) -> None:
        super()._layout()
        if self.data is None:
            return
        w, h = self.width(), self.height()
        for slot, button in enumerate(self.rows):
            index = 3 * self.page + slot
            detail = self.expanded is not None
            visible = self.current and index < len(self.data.items) and (not detail or slot == 0)
            button.setVisible(visible)
            if visible:
                button.setAccessibleName("Back to list" if detail else self.row_name(index))
                button.setGeometry(
                    round(0.035 * w),
                    round(h * (0.25 + slot * 0.225)),
                    round(0.93 * w),
                    round(h * (0.675 if detail else 0.225)),
                )

    def draw(self, c: Canvas) -> None:
        c.rule(0.25)
        if not self.data.items:
            c.text(self.empty, 0.06, 0.57, 0.88, 1.32, MUTED, align=Qt.AlignHCenter)
            return
        if self.expanded is not None:
            item = self.data.items[self.expanded]
            c.icon("chevron-left", 0.072, 0.35, 1, self.color)
            c.text(item.value or self.data.title, 0.112, 0.35, 0.82, 0.95, self.color, bold=True)
            c.paragraph(item.label, 0.43, 0.62 if item.detail else 0.9, 1.22)
            if item.detail:
                c.paragraph(item.detail, 0.63, 0.93, 1, MUTED)
            return
        for slot, item in enumerate(self.data.items[3 * self.page : 3 * self.page + 3]):
            y = 0.3625 + 0.225 * slot
            if slot:
                c.rule(y - 0.1125)
            self.draw_row(c, item, y, 3 * self.page + slot)

    def draw_row(self, c: Canvas, item: Row, y: float, index: int) -> None:
        if item.value:
            c.text(item.value, 0.06, y, 0.225, 1, self.color, bold=True)
        self.label(c, item, 0.305 if item.value else 0.06, y, 0.89)
        c.icon("chevron-right", 0.924, y, 0.9, MUTED)

    @staticmethod
    def label(c: Canvas, item: Row, left: float, y: float, right: float) -> None:
        c.text(item.label, left, y - 0.04 if item.detail else y, right - left, 1.04, bold=True)
        if item.detail:
            c.text(item.detail, left, y + 0.051, right - left, 0.83, MUTED)

    def badge(self, c: Canvas, value: str, y: float) -> None:
        box = QRectF(c.w * 0.66, (y - 0.069) * c.h, c.w * 0.29, 0.138 * c.h)
        c.p.setBrush(QColor("#17ffffff"))
        c.p.setPen(Qt.NoPen)
        c.p.drawRoundedRect(box, box.height() / 2, box.height() / 2)
        c.text(value, 0.672, y, 0.266, 0.94, self.color, bold=True, align=Qt.AlignHCenter)
