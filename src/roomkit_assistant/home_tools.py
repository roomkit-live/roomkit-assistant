"""Private smart home reads and independently authorized changes."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from roomkit_assistant.cards.home.reading import HomeReading, HomeTap, home_card
from roomkit_assistant.home_control import CONTROL, controller, model_command
from roomkit_assistant.home_sources import home_backend
from roomkit_assistant.tool_catalog import disabled_tools

logger = logging.getLogger(__name__)

NAME = "get_home_status"
NAMES = frozenset({NAME, CONTROL})


class HomeService:
    def __init__(self, adapters: dict[str, Any]) -> None:
        self._adapters = adapters
        self._sequence = 0
        self._busy = False
        self.latest: HomeReading | None = None

    @classmethod
    def create(
        cls, settings: dict, active: Callable[[], bool] | None = None
    ) -> HomeService | None:
        adapters = {}
        off = disabled_tools(settings)
        if NAME not in off:
            try:
                from roomkit_tools import GetHomeStatus, HomeStatusTool

                backend = home_backend(settings)
                if backend is not None:
                    adapters[NAME] = GetHomeStatus(HomeStatusTool(backend=backend))
            except ImportError:
                pass
        if CONTROL not in off and active is not None and (control := controller(settings, active)):
            adapters[CONTROL] = control
        return cls(adapters) if adapters else None

    def definitions(self, *, cards: bool) -> list[dict]:
        return [self.definition(cards=cards, name=name) for name in self._adapters]

    def definition(self, *, cards: bool, name: str = NAME) -> dict:
        definition = self._adapters[name].definition
        fields = definition["parameters"]["properties"]
        for field in fields.values():
            if isinstance(field.get("type"), list):
                field["type"] = next(t for t in field["type"] if t != "null")
        if name == NAME:
            definition["description"] += (
                " Keep device and room names. Omit unused filters or send empty strings. "
                "Never search the web for home states."
            )
        else:
            fields["action"]["enum"] = ["on", "off", "set_level"]
            fields["category"]["enum"] = ["light", "switch"]
            fields["level"]["description"] = (
                "Brightness for set_level only. For on or off, omit this field or use 0."
            )
            if "hue" in fields and "kelvin" in fields:
                fields["action"]["enum"].extend(["set_color", "set_white"])
                fields["level"]["description"] = (
                    "Brightness for set_level, 0 to 100. For color or white use 1 to 100 "
                    "only if requested. Otherwise omit or use 0 to keep brightness."
                )
                fields["saturation"]["description"] = (
                    "Saturation for set_color, 1 to 100. Use 100 for vivid colors."
                )
                fields["kelvin"]["description"] = (
                    "For set_white only. Warm 2700 K, neutral 4000 K, cool 6000 K."
                )
            fields["device"]["description"] = (
                "Copy the label from the reading, even when the name sounds like a room."
            )
            fields["room"]["description"] = (
                "Only the assigned room. Omit or use an empty string if none was reported. "
                "Required for all_lights."
            )
        if cards:
            definition["description"] += " The card updates automatically. Do not use show_card."
        return {"type": "function", **definition}

    async def call(
        self, name: str, arguments: dict, *, tap: HomeTap | None = None
    ) -> tuple[str, HomeReading | None]:
        from roomkit.core.exceptions import ToolRefusedError
        from roomkit.tools.context import current_tool_call

        change = name == CONTROL
        if name not in self._adapters or (tap and tap.reading is not self.latest):
            return '{"error":"Home access unavailable."}', None
        if self._busy:
            return '{"error":"Home change in progress. Do not retry automatically."}', None
        if change:
            if tap is None:
                arguments = model_command(arguments)
            self._busy = True
        self._sequence += 1
        sequence = self._sequence
        try:
            text = await self._adapters[name].handler(name, arguments)
            if sequence != self._sequence:
                return text, None
            card = home_card(json.loads(text), arguments, controls=CONTROL in self._adapters)
            if tap and len(card.items) == 1:
                previous = tap.reading
                rows = list(previous.items)
                rows[tap.index] = card.items[0]
                targets = list(previous.targets)
                targets[tap.index] = card.targets[0]
                card = previous.model_copy(
                    update={"items": rows, "targets": tuple(targets), "confirmed": card.confirmed}
                )
            self.latest = card
            return text, card
        except ToolRefusedError:
            if change:
                logger.info(
                    "Home control refused (device supplied=%s, room supplied=%s, "
                    "level supplied=%s, group requested=%s)",
                    bool(arguments.get("device")),
                    bool(arguments.get("room")),
                    arguments.get("level") is not None,
                    arguments.get("all_lights") is True,
                )
                return (
                    '{"error":"No command sent. Check the exact device label, assigned room '
                    'and supported controls. Ask for clarification. Do not retry automatically."}',
                    None,
                )
            return (
                '{"error":"Invalid home filters. Ask for the room or device. Do not retry."}',
                None,
            )
        except Exception:
            # Transport errors can include private device data or authentication information.
            if change:
                return '{"error":"Unconfirmed. Check status. Do not repeat the command."}', None
            return (
                '{"error":"Home source unavailable. Do not retry or guess device states."}',
                None,
            )
        finally:
            if change:
                self._busy = False
            if call := current_tool_call():
                call.structured_content = None
