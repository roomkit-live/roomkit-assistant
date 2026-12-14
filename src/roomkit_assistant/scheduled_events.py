"""User-defined reminders. The native source owns all calendar arithmetic."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import roomkit_tools
from roomkit.models import EventReport, InboundMessage, TextContent
from roomkit.sources import SourceProvider
from roomkit_tools import InvalidInputError, reported_events

SETTING = "event_schedules"
SOURCE = "schedule"

# The app also runs with roomkit-tools 0.4.0, before schedules were added.
_schedule = getattr(roomkit_tools, "Schedule", None)
_stream = getattr(roomkit_tools, "ScheduleEventSource", None)


def available() -> bool:
    return _schedule is not None and _stream is not None


def definitions(raw: str) -> Iterator[dict[str, Any]]:
    """Never let one bad reminder disable unrelated sources."""
    try:
        entries = json.loads(raw)
    except (ValueError, TypeError):
        return
    if not isinstance(entries, list):
        return
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("when"), dict):
            continue
        key = entry.get("id")
        if not isinstance(key, str) or not key.isalnum() or len(key) > 32 or key in seen:
            continue
        if any(
            not isinstance(entry.get(field, ""), str)
            for field in ("label", "mode", "room", "instruction")
        ):
            continue
        # Reject malformed shapes before the editor can give them working defaults.
        when = entry["when"]
        match when:
            case {"once": str()} if len(when) == 1:
                pass
            case {"interval_seconds": int(seconds), "anchor": str(anchor)} if (
                len(when) == 2 and anchor and 60 <= seconds <= 525600 * 60 and seconds % 60 == 0
            ):
                pass
            case {"cron": str(), "timezone": str()} if len(when) == 2:
                pass
            case _:
                continue
        seen.add(key)
        yield entry


def upcoming(when: dict[str, Any], *, after: datetime | None = None) -> datetime | None:
    """Check the same options that will be used to open a stream."""
    if _schedule is None or _stream is None:
        return None
    try:
        result = _schedule(**when).next_after((after or datetime.now(UTC)).isoformat())
        return datetime.fromisoformat(result).astimezone() if result else None
    except (InvalidInputError, TypeError, ValueError, OverflowError):
        return None


@dataclass(frozen=True)
class Reminder:
    key: str
    label: str
    when: dict[str, Any]

    @property
    def channel(self) -> str:
        return f"schedule-{self.key}"

    def __call__(self) -> SourceProvider:
        def open_events() -> Any:
            if _schedule is None or _stream is None:
                raise RuntimeError("Scheduling is unavailable")
            return _stream(_schedule(**self.when))

        def to_message(event: dict[str, Any]) -> InboundMessage:
            return InboundMessage(
                channel_id=self.channel,
                sender_id=SOURCE,
                content=TextContent(body=f"Reminder · {self.label}"),
                report=EventReport(source=SOURCE, kind="schedule_due"),
                metadata={"schedule_id": self.key, "scheduled_at": event["scheduled_at"]},
            )

        return reported_events(SOURCE, open_events, to_message=to_message)
