"""Home readings with explicit actions in the expanded device view."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from roomkit_assistant.cards.home.controls import LightControls, segment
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
        self.buttons = [segment(self, "Off"), segment(self, "On")]
        self.buttons[0].clicked.connect(lambda: self._send("off"))
        self.buttons[1].clicked.connect(lambda: self._send("on"))
        self.lighting = LightControls(self)
        self.lighting.requested.connect(self._send)
        self.lighting.interacted.connect(self.interacted)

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

    def activate(self) -> None:
        if self.pending is None:
            super().activate()

    def _target(self) -> HomeTarget | None:
        if isinstance(self.data, HomeReading) and self.data.targets and self.expanded is not None:
            return self.data.targets[self.expanded]
        return None

    def _send(self, action: str, value: int | None = None) -> None:
        if self.pending or not self.isVisible() or not self.current or not self.isEnabled():
            return
        target = self._target()
        if not target or self.expanded is None or not isinstance(self.data, HomeReading):
            return
        if not target.allows(action):
            return
        self.pending = HomeTap(self.data, self.expanded, action, value)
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
        if not hasattr(self, "lighting"):
            return
        target = self._target()
        w, h = self.width(), self.height()
        visible = bool(self.current and target)
        controls = bool(target and target.adjustable)
        if target:
            self.rows[0].resize(
                round(w * (0.6 if controls else 0.93)), round(h * (0.24 if controls else 0.38))
            )
        for index, button in enumerate(self.buttons):
            button.setVisible(visible)
            if visible and target and self.expanded is not None:
                button.setAccessibleName(f"{target.label} · {button.text()}")
                button.setChecked(self.data.items[self.expanded].value == button.text().lower())
                button.setEnabled(self.pending is None)
                width = w * (0.15 if controls else 0.45)
                button.setGeometry(
                    round(w * (0.65 if controls else 0.05) + index * width) + 2,
                    round(h * (0.29 if controls else 0.675)),
                    round(width) - 4,
                    round(h * (0.19 if controls else 0.235)),
                )
        self.lighting.setGeometry(
            round(w * 0.055), round(h * 0.5), round(w * 0.89), round(h * 0.45)
        )
        self.lighting.bind(target if self.current else None, busy=self.pending is not None)

    def draw(self, c: Canvas) -> None:
        target = self._target()
        if target is None or self.expanded is None:
            super().draw(c)
            return
        item = self.data.items[self.expanded]
        c.rule(0.25)
        compact = target.adjustable
        c.icon("chevron-left", 0.072, 0.37, 1, self.color)
        width = 0.51 if compact else 0.83
        c.text(item.label, 0.115, 0.325 if compact else 0.36, width, 1.05, bold=True)
        detail = "  ·  ".join(filter(None, (item.value, target.room)))
        c.text(detail, 0.115, 0.432 if compact else 0.535, width, 0.86 if compact else 0.96, MUTED)

    def draw_row(self, c: Canvas, item: Row, y: float, index: int) -> None:
        self.label(c, item, 0.06, y, 0.64)
        self.badge(c, item.value, y)
