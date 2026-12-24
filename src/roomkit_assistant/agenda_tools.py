"""Bind each private read tool to its own host-selected provider."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from roomkit_assistant import scheduled_events
from roomkit_assistant.automation_reminders import AutomationReminders
from roomkit_assistant.cards.agenda.reading import agenda_card
from roomkit_assistant.cards.reminders.reading import reminders_card
from roomkit_assistant.cards.schema import Snapshot

logger = logging.getLogger(__name__)
SETTINGS = {"get_agenda": "calendar_provider", "get_reminders": "reminders_provider"}


class AccessError(Exception):
    """Why a source cannot be read, safe to show."""


@dataclass(frozen=True)
class Provider:
    label: str
    build: Callable[[], Any]
    hint: str = ""


def providers(name: str) -> dict[str, Provider]:
    """Only expose installed sources. Listing them never opens a store."""
    try:
        from roomkit_tools.agenda import AppleCalendar, AppleReminders
    except ImportError:
        return {}
    choices = {}
    if name == "get_agenda":
        if AppleCalendar().is_available():
            choices["apple-calendar"] = Provider("Apple Calendar", AppleCalendar)
    elif name == "get_reminders":
        if AppleReminders().is_available():
            choices["apple-reminders"] = Provider("Apple Reminders", AppleReminders)
        if scheduled_events.available():
            choices["automations"] = Provider(
                "Local automations",
                AutomationReminders,
                " Returns the next occurrence per active local automation in the requested range.",
            )
    return choices


async def check_access(name: str, key: str) -> None:
    """Read today from one source and discard it, when the user asks in Settings.
    macOS asks for access the first time."""
    from roomkit_tools import LimitExceededError, ToolError

    source = providers(name).get(key)
    if source is None:
        raise AccessError("Unavailable on this Mac.")
    backend, today = source.build(), date.today().isoformat()
    try:
        await (backend.events if name == "get_agenda" else backend.reminders)(today)
    except LimitExceededError:
        raise AccessError(
            "No answer in time. If macOS asked for access, allow it, then test again."
        ) from None
    except ToolError as exc:
        raise AccessError(str(exc)) from None


def connection_hint(settings: dict, off: frozenset[str]) -> str:
    """Help users connect a missing source without claiming an OS permission failure."""
    missing = [
        label
        for name, label in (
            ("get_agenda", "Calendar provider"),
            ("get_reminders", "Reminders provider"),
        )
        if name not in off and settings.get(SETTINGS[name]) == "" and providers(name)
    ]
    if not missing:
        return ""
    return (
        f"Unconfigured in this app: {', '.join(missing)}. If asked about a missing source "
        "and no other connected tool can answer, guide the user to select the relevant "
        "provider in Settings → Tools & Skills → Built-in tools → Calendar and reminders. "
        "Do not claim permission was denied."
    )


class AgendaService:
    """A single session binding. A slow lookup must not replace a newer card."""

    def __init__(
        self, adapter: Any, source: Provider, render: Callable[[dict, str], Snapshot]
    ) -> None:
        self._adapter = adapter
        self._source = source
        self._render = render
        self._sequence = 0

    @classmethod
    def create(cls, name: str, settings: dict) -> AgendaService | None:
        selected = settings.get(SETTINGS[name])
        if not selected:
            return None
        provider = providers(name).get(selected)
        if provider is None:
            return None

        from roomkit_tools import AgendaTool, GetAgenda, GetReminders, RemindersTool

        backend = provider.build()
        if name == "get_agenda":
            return cls(GetAgenda(AgendaTool(backend=backend)), provider, agenda_card)
        return cls(GetReminders(RemindersTool(backend=backend)), provider, reminders_card)

    def definition(self, *, cards: bool) -> dict:
        definition = self._adapter.definition
        schema = definition["parameters"]
        schema["properties"]["date"]["type"] = "string"
        hint = " Use only for the user's own requests. Never search the web for this data."
        hint += self._source.hint
        if cards:
            hint += " The app displays the result automatically. Do not call show_card."
        return {
            "type": "function",
            "name": definition["name"],
            "description": definition["description"] + hint,
            "parameters": schema,
        }

    async def call(self, name: str, arguments: dict) -> tuple[str, Snapshot | None]:
        from roomkit.core.exceptions import ToolRefusedError
        from roomkit.tools.context import current_tool_call

        self._sequence += 1
        sequence = self._sequence
        try:
            text = await self._adapter.handler(name, arguments)
        except ToolRefusedError as exc:
            return json.dumps({"error": str(exc), "instruction": "Do not retry."}), None
        except Exception:
            # Service exceptions can include account details and calendar data.
            return '{"error":"Source unavailable. Do not retry or invent entries."}', None
        finally:
            if call := current_tool_call():
                call.structured_content = None
        if sequence == self._sequence:
            try:
                return text, self._render(json.loads(text), self._source.label)
            except (KeyError, TypeError, ValueError, OverflowError):
                logger.warning("Calendar or reminder result could not be displayed")
        return text, None
