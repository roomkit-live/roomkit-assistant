"""Display data for one approved call. No numbers, call handles or tool arguments."""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic

from roomkit_assistant.cards.timer.model import clock

_STATES = {
    "accepted": "Calling…",
    "answered": "Connected",
    "ending": "Ending…",
    "completed": "Call ended",
    "no_reply": "No reply",
    "busy": "Busy",
    "rejected": "Declined",
    "no_answer": "No answer",
    "cancelled": "Cancelled",
    "transferred": "Transferred",
    "failed": "Call failed",
}


@dataclass(frozen=True)
class PhoneCard:
    contact: str
    service: str
    status: str = "accepted"
    answered_at: float | None = None
    duration: float | None = None
    can_stop: bool = False
    reply: str = ""
    warning: str = ""

    @property
    def active(self) -> bool:
        return self.status in {"accepted", "answered", "ending"}

    @property
    def state(self) -> str:
        if self.warning:
            return "Hang-up unconfirmed" if not self.active else "Could not hang up"
        if self.status == "cancelled" and self.answered_at is not None:
            return "Call ended"
        return _STATES.get(self.status, "Call status unknown")

    def elapsed(self) -> str:
        seconds = self.duration
        if self.answered_at is not None and self.active:
            seconds = monotonic() - self.answered_at
        return clock(max(0, int(seconds))) if seconds is not None else ""
