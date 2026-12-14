"""Private smart home reads, bound to the source selected by the user."""

from __future__ import annotations

import json
from typing import Any

from roomkit_assistant.cards.home.reading import HomeReading, home_card
from roomkit_assistant.home_sources import home_backend

NAME = "get_home_status"


class HomeService:
    def __init__(self, adapter: Any) -> None:
        self._adapter = adapter
        self._sequence = 0

    @classmethod
    def create(cls, settings: dict) -> HomeService | None:
        try:
            from roomkit_tools import GetHomeStatus, HomeStatusTool

            backend = home_backend(settings)
        except ImportError:
            return None
        if backend is None:
            return None
        return cls(GetHomeStatus(HomeStatusTool(backend=backend)))

    def definition(self, *, cards: bool) -> dict:
        definition = self._adapter.definition
        fields = definition["parameters"]["properties"]
        for key, field in fields.items():
            field["type"] = "boolean" if key == "only_on" else "string"
        definition["description"] += (
            " Keep the user's device and room names. Omit unused filters or send empty strings. "
            "Never search the web for home states."
        )
        if cards:
            definition["description"] += " The card updates automatically. Do not use show_card."
        return {"type": "function", **definition}

    async def call(self, name: str, arguments: dict) -> tuple[str, HomeReading | None]:
        from roomkit.core.exceptions import ToolRefusedError
        from roomkit.tools.context import current_tool_call

        self._sequence += 1
        sequence = self._sequence
        try:
            text = await self._adapter.handler(name, arguments)
            card = home_card(json.loads(text), arguments) if sequence == self._sequence else None
            return text, card
        except ToolRefusedError:
            return (
                '{"error":"Invalid home filters. Ask for the room or device. Do not retry."}',
                None,
            )
        except Exception:
            # Transport errors can include private device data or authentication information.
            return (
                '{"error":"Home source unavailable. Do not retry or guess device states."}',
                None,
            )
        finally:
            if call := current_tool_call():
                call.structured_content = None
