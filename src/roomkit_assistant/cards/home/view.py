"""Home readings with explicit actions in the expanded device view."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QPushButton, QWidget

from roomkit_assistant.cards.home.reading import HomeReading, HomeTap, HomeTarget
from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.rows import RowPanel
from roomkit_assistant.cards.schema import Row, Rows


class HomeButton(RowPanel):
    command = Signal(object)
    header_icon = "house"
    tint = "#285e68"
    color = "#9aefdc"
    private = True
    empty = "No matching devices"
    lifetime = 90

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.pending: HomeTap | None = None
        self.notice = ""
        self._notice_index: int | None = None
        self.buttons = []
        for label in ("Off", "On", "25%", "50%", "75%", "100%"):
            button = QPushButton(label, self)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _=False, value=label: self._send(value))
            button.setStyleSheet(
                "QPushButton { color: white; background: #20ffffff; font-weight: 600;"
                " border: 1px solid #35ffffff; border-radius: 10px; padding: 0; }"
                "QPushButton:hover, QPushButton:focus { background: #42ffffff;"
                "border-color: #9aefdc; }"
                "QPushButton:pressed { background: #49857e; }"
                "QPushButton:disabled { color: #80ffffff; }"
            )
            button.hide()
            self.buttons.append(button)

    def display(self, data: Rows) -> None:
        self.pending = None
        self._notice_index = None
        self.notice = ""
        super().display(data)
        if (
            isinstance(data, HomeReading)
            and data.confirmed is not None
            and len(data.items) == 1
            and data.targets
            and data.targets[0]
        ):
            self.expanded = 0
            self.present(self.current)

    def _target(self) -> HomeTarget | None:
        if isinstance(self.data, HomeReading) and self.data.targets and self.expanded is not None:
            return self.data.targets[self.expanded]
        return None

    def _send(self, label: str) -> None:
        if self.pending or not self.isVisible() or not self.current or not self.isEnabled():
            return
        target = self._target()
        if not target or self.expanded is None or not isinstance(self.data, HomeReading):
            return
        level = int(label[:-1]) if label.endswith("%") else None
        if level is not None and not target.dimmable:
            return
        self.pending = HomeTap(
            self.data, self.expanded, "set_level" if level else label.lower(), level
        )
        self._notice_index = self.expanded
        self.notice = "Checking…"
        self.interacted.emit()
        self.present(True)
        self.command.emit(self.pending)

    def finished(self, tap: HomeTap, observed: HomeReading | None) -> None:
        if tap is not self.pending or self.data is not tap.reading:
            return
        self.pending = None
        if observed is not None:
            self.data = observed
            if not observed.items:
                self.expanded = None
                self.page = 0
        self.notice = "Confirmed" if observed and observed.confirmed else "Not confirmed"
        self.present(self.current)

    def heading(self) -> str:
        if self.notice:
            if self.expanded == self._notice_index or not self.data.items:
                return self.notice
            return super().heading()
        if isinstance(self.data, HomeReading) and self.data.confirmed is not None:
            return "Confirmed" if self.data.confirmed else "Not confirmed"
        return super().heading()

    def _layout(self) -> None:
        super()._layout()
        if not hasattr(self, "buttons"):
            return
        target = self._target()
        count = 6 if target and target.dimmable else 2
        w, h = self.width(), self.height()
        if target:
            self.rows[0].resize(round(w * 0.93), round(h * 0.38))
        for index, button in enumerate(self.buttons):
            visible = bool(self.current and target and index < count)
            button.setVisible(visible)
            if visible and target:
                button.setAccessibleName(f"{target.label} · {button.text()}")
                button.setEnabled(self.pending is None)
                width = w * 0.9 / count
                button.setGeometry(
                    round(w * 0.05 + index * width) + 2,
                    round(h * 0.675),
                    round(width) - 4,
                    round(h * 0.235),
                )

    def draw(self, c: Canvas) -> None:
        if not self._target() or self.expanded is None:
            super().draw(c)
            return
        item = self.data.items[self.expanded]
        c.rule(0.25)
        c.icon("chevron-left", 0.072, 0.36, 1, self.color)
        c.text(item.label, 0.115, 0.36, 0.83, 1.11, bold=True)
        c.text(
            "  ·  ".join(filter(None, (item.value, item.detail))), 0.115, 0.535, 0.83, 0.96, MUTED
        )

    def draw_row(self, c: Canvas, item: Row, y: float, index: int) -> None:
        self.label(c, item, 0.06, y, 0.64)
        self.badge(c, item.value, y)
