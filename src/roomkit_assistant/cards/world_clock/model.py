"""The model chooses a place. Qt supplies the clock and local date."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import field_validator

if TYPE_CHECKING:
    from PySide6.QtCore import QDateTime

from roomkit_assistant.cards.schema import Label, Snapshot


class WorldClock(Snapshot):
    kind = "world_clock"
    usage = "location, timezone (IANA, e.g. Asia/Tokyo). Returns the actual local time."
    location: Label
    timezone: Label

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value: str) -> str:
        from PySide6.QtCore import QTimeZone

        if not value.isascii() or not QTimeZone.isTimeZoneIdAvailable(value.encode()):
            raise ValueError("Unknown IANA time zone")
        return value

    def now(self) -> QDateTime:
        from PySide6.QtCore import QDateTime, QTimeZone

        return QDateTime.currentDateTime().toTimeZone(QTimeZone(self.timezone.encode()))

    def result(self) -> dict[str, str]:
        return {**super().result(), "local_time": self.now().toString("yyyy-MM-dd HH:mm t")}
