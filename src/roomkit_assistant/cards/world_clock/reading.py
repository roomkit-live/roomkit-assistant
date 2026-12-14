"""Project trusted clock results into live comparisons, fixed conversions and dates."""

from datetime import date
from typing import ClassVar

from PySide6.QtCore import QDateTime, QTimeZone

from roomkit_assistant.cards.schema import Data, Label, Snapshot
from roomkit_assistant.cards.world_clock.model import WorldClock


class Reading(Data):
    location: Label
    day: date
    time: Label
    utc_offset: Label
    day_offset: int

    @property
    def calendar(self) -> str:
        return self.day.strftime("%a %d %b")

    @property
    def shift(self) -> str:
        if not self.day_offset:
            return ""
        unit = "day" if abs(self.day_offset) == 1 else "days"
        return f"{self.day_offset:+d} {unit}"


class ClockBoard(Snapshot):
    """Live clocks share an instant. A requested conversion stays fixed."""

    kind: ClassVar[str] = WorldClock.kind
    live: tuple[WorldClock, ...] = ()
    fixed: tuple[Reading, ...] = ()

    def readings(self) -> tuple[Reading, ...]:
        return self.fixed or live_readings(self.live, QDateTime.currentDateTimeUtc())


class CalendarDay(Snapshot):
    kind: ClassVar[str] = WorldClock.kind
    location: Label
    day: date
    week: int
    week_year: int
    quarter: int

    @property
    def details(self) -> str:
        week = f"Week {self.week}"
        if self.week_year != self.day.year:
            week += f" of {self.week_year}"
        return f"{week}   ·   Q{self.quarter}"


def live_readings(places: tuple[WorldClock, ...], at: QDateTime) -> tuple[Reading, ...]:
    """Compute date rollovers relative to the first place at each tick."""
    rows: list[Reading] = []
    for place in places:
        now = at.toTimeZone(QTimeZone(place.timezone.encode()))
        local = now.date()
        day = date(local.year(), local.month(), local.day())
        minutes = now.offsetFromUtc() // 60
        hours, remainder = divmod(abs(minutes), 60)
        if len(places) == 1:
            day_offset = at.toLocalTime().date().daysTo(local)
        else:
            day_offset = (day - rows[0].day).days if rows else 0
        rows.append(
            Reading(
                location=place.location,
                day=day,
                time=now.toString("HH:mm"),
                utc_offset=f"{'-' if minutes < 0 else '+'}{hours:02}:{remainder:02}",
                day_offset=day_offset,
            )
        )
    return tuple(rows)


def _converted(row: dict) -> Reading:
    return Reading(
        location=row["location"],
        day=date.fromisoformat(row["date"]),
        time=row["time"][:5],
        utc_offset=row["utc_offset"],
        day_offset=row["day_offset"],
    )


def clock_card(name: str, data: dict) -> ClockBoard | CalendarDay:
    if name == "convert_time":
        return ClockBoard(fixed=(_converted(data["source"]), _converted(data["destination"])))
    if name == "get_current_time":
        return ClockBoard(
            live=tuple(
                WorldClock(location=row["location"], timezone=row["timezone"])
                for row in [data["primary"], *data["compare"]]
            )
        )
    return CalendarDay(
        location=data["location"],
        day=date.fromisoformat(data["date"]),
        week=data["week_number"],
        week_year=data["week_year"],
        quarter=data["quarter"],
    )
