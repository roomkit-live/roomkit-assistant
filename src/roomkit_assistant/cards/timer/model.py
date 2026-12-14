"""One logical timer can span several native alarms as the user pauses it."""

from __future__ import annotations

import math
from dataclasses import dataclass


def clock(seconds: int) -> str:
    minutes, secs = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours}:" if hours else "") + f"{minutes:02d}:{secs:02d}"


@dataclass(frozen=True)
class Timer:
    id: int
    seconds: int
    label: str
    alarm_id: int | None
    deadline: float
    paused_seconds: int | None = None

    @property
    def paused(self) -> bool:
        return self.paused_seconds is not None

    def remaining(self, now: float) -> int:
        if self.paused_seconds is not None:
            return self.paused_seconds
        # Match the desktop alarm's wall clock, including time asleep.
        return max(0, math.ceil(self.deadline - now))

    def info(self, now: float) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "seconds": self.seconds,
            "remaining_seconds": self.remaining(now),
            "paused": self.paused,
        }
