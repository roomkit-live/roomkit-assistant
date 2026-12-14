"""One clock slot for live readings, date information and frozen conversions."""

from PySide6.QtCore import QDateTime, Qt

from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.cards.world_clock.model import WorldClock
from roomkit_assistant.cards.world_clock.reading import (
    CalendarDay,
    ClockBoard,
    Reading,
    live_readings,
)

_CENTER = Qt.AlignHCenter


class ClockButton(Panel):
    header_icon = "clock"
    color = "#a9e3ff"
    data: WorldClock | ClockBoard | CalendarDay

    def heading(self) -> str:
        if isinstance(self.data, WorldClock | CalendarDay):
            return self.data.location
        if self.data.fixed:
            return "Time conversion"
        return self.data.live[0].location if len(self.data.live) == 1 else "World clock"

    def _rows(self) -> tuple[Reading, ...]:
        if isinstance(self.data, WorldClock):
            return live_readings((self.data,), QDateTime.currentDateTimeUtc())
        if isinstance(self.data, ClockBoard):
            return self.data.readings()
        return ()

    def summary(self) -> str:
        if isinstance(self.data, CalendarDay):
            return f"{self.data.day:%A %d %B %Y}, {self.data.details}"
        return ". ".join(
            f"{row.location} {row.time}, {row.calendar} {row.day.year}, "
            f"UTC{row.utc_offset} {row.shift}".strip()
            for row in self._rows()
        )

    def tick(self) -> None:
        if (
            isinstance(self.data, CalendarDay)
            or isinstance(self.data, ClockBoard)
            and self.data.fixed
        ):
            return
        if self.summary() not in self.accessibleName():
            self.describe()
            self.update()

    def draw(self, c: Canvas) -> None:
        if isinstance(self.data, CalendarDay):
            day = self.data.day
            c.text(day.strftime("%A"), 0.05, 0.34, 0.9, 1.14, MUTED, align=_CENTER)
            c.text(day.strftime("%d %B %Y"), 0.04, 0.55, 0.92, 1.95, bold=True, align=_CENTER)
            c.text(self.data.details, 0.05, 0.81, 0.9, 1, self.color, align=_CENTER)
            return
        rows = self._rows()
        if len(rows) == 1:
            row = rows[0]
            c.text(row.time, 0.06, 0.47, 0.88, 3.45, bold=True, align=_CENTER)
            detail = f"{row.calendar}  ·  UTC{row.utc_offset}"
            if row.shift:
                detail += f"  ·  {row.shift}"
            c.text(detail, 0.04, 0.79, 0.92, 1, MUTED, align=_CENTER)
        elif len(rows) == 2:
            self._pair(c, rows)
        else:
            self._list(c, rows)

    def _pair(self, c: Canvas, rows: tuple[Reading, ...]) -> None:
        c.rule(0.25)
        if isinstance(self.data, ClockBoard) and self.data.fixed:
            c.icon("chevron-right", 0.5, 0.53, 1.2, self.color)
        for index, row in enumerate(rows):
            left = 0.028 + index * 0.485
            c.text(row.location, left, 0.36, 0.46, 1.06, self.color, bold=True, align=_CENTER)
            c.text(row.time, left, 0.535, 0.46, 2.38, bold=True, align=_CENTER)
            c.text(f"{row.calendar} {row.day.year}", left, 0.715, 0.46, 0.96, MUTED, align=_CENTER)
            detail = f"UTC{row.utc_offset}"
            if row.shift:
                detail += f" · {row.shift}"
            c.text(detail, left, 0.855, 0.46, 0.83, self.color, align=_CENTER)

    def _list(self, c: Canvas, rows: tuple[Reading, ...]) -> None:
        height = 0.71 / len(rows)
        for index, row in enumerate(rows):
            y = 0.245 + height * (index + 0.5)
            c.rule(y - height / 2)
            c.text(row.location, 0.055, y, 0.33, 1.06, bold=True)
            c.text(row.calendar, 0.39, y - 0.037, 0.35, 0.82, MUTED)
            offset = f"UTC{row.utc_offset}"
            if row.shift:
                offset += f" · {row.shift}"
            c.text(offset, 0.39, y + 0.039, 0.35, 0.74, self.color)
            c.text(row.time, 0.735, y, 0.21, 1.31, bold=True, align=Qt.AlignRight)
