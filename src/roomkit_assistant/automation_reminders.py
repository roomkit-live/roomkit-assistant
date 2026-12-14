"""Expose upcoming local reminders without running their automation rules."""

from datetime import UTC, datetime, timedelta
from typing import Any

from roomkit_assistant import scheduled_events
from roomkit_assistant.settings import load_setting


class AutomationReminders:
    """One next occurrence per active rule, optionally within a local day."""

    def name(self) -> str:
        return "automations"

    async def reminders(self, date: str | None) -> list[dict[str, Any]]:
        from roomkit_assistant.event_sources import configured_sources

        after = datetime.now(UTC)
        if date:
            midnight = datetime.fromisoformat(date).astimezone(UTC)
            after = max(after, midnight - timedelta(seconds=1))

        # Reuse the same delivery checks as Automations without opening any sources.
        def read(key: str) -> Any:
            if key in (scheduled_events.SETTING, "conversation_memory"):
                return load_setting(key)
            return None

        rows = []
        for rule in configured_sources(read):
            reminder = rule.open_source
            if isinstance(reminder, scheduled_events.Reminder):
                due = scheduled_events.upcoming(reminder.when, after=after)
                if due and (not date or due.date().isoformat() == date):
                    rows.append({"title": reminder.label, "due": due.strftime("%Y-%m-%dT%H:%M")})
        return rows
