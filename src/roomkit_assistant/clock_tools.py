"""Expose offline clock tools while keeping older local date and time calls working."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from roomkit_assistant.cards.schema import Snapshot
from roomkit_assistant.cards.world_clock.reading import clock_card

logger = logging.getLogger(__name__)

NAMES = frozenset({"get_current_time", "get_current_date", "get_date_info", "convert_time"})
_LOCAL = {"get_current_time", "get_current_date"}


class ClockTools:
    """One clock for a session. The existing Date switch also controls its richer replacement."""

    def __init__(self, adapters: dict[str, Any], current: Any) -> None:
        self._current = current
        self._adapters = adapters
        self._sequence = 0

    @classmethod
    def create(cls, *, backend: Any = None) -> ClockTools | None:
        try:
            from roomkit_tools import (
                ConvertTime,
                ConvertTimeTool,
                CurrentTimeTool,
                DateInfoTool,
                GetCurrentTime,
                GetDateInfo,
            )
            from roomkit_tools.clock import SystemClock
        except ImportError:
            return None  # Keep the original local tools on older builds.
        clock = SystemClock() if backend is None else backend
        current = CurrentTimeTool(backend=clock)
        return cls(
            {
                "get_current_time": GetCurrentTime(current),
                "get_date_info": GetDateInfo(DateInfoTool(backend=clock)),
                "convert_time": ConvertTime(ConvertTimeTool(backend=clock)),
            },
            current,
        )

    async def local_time(self) -> dict:
        """Fetch a turn note without creating activity, structured output or a card."""
        reading: dict = (await self._current.get_current_time())["data"]["primary"]
        return reading

    @staticmethod
    def enabled(name: str, off: frozenset[str]) -> bool:
        if name in ("get_current_date", "get_date_info"):
            return "get_current_date" not in off and "get_date_info" not in off
        return name not in off

    def install(self, builtin: list[dict], off: frozenset[str], *, cards: bool) -> None:
        builtin[:] = [tool for tool in builtin if tool["name"] not in _LOCAL]
        for name, adapter in self._adapters.items():
            if not self.enabled(name, off):
                continue
            definition = adapter.definition
            schema = definition["parameters"]
            for key, field in schema["properties"].items():
                if key == "compare":
                    field.update(type="array", items={"type": "string"}, maxItems=3)
                else:
                    field["type"] = "string"
            hint = " Use this directly, without a web search."
            if cards:
                hint += " The app displays the result automatically. Do not call show_card."
            builtin.append(
                {"type": "function", **definition, "description": definition["description"] + hint}
            )

    async def call(
        self, name: str, arguments: dict, display: Callable[[Snapshot], None] | None
    ) -> str:
        from roomkit.core.exceptions import ToolFailedError, ToolRefusedError

        if display is not None:
            self._sequence += 1
        sequence = self._sequence
        actual = "get_date_info" if name == "get_current_date" else name
        try:
            text = await self._adapters[actual].handler(actual, arguments)
        except (ToolRefusedError, ToolFailedError) as exc:
            return json.dumps(
                {"error": str(exc), "instruction": "Ask for clarification before retrying."}
            )
        data = json.loads(text)
        if display is not None and sequence == self._sequence:
            try:
                card = clock_card(actual, data)
            except (KeyError, TypeError, ValueError, OverflowError):
                logger.warning("Clock reading could not be displayed")
            else:
                display(card)
        if name == "get_current_date":
            return json.dumps({"date": data["date"], "day": data["day_of_week"]})
        if name == "get_current_time":
            # Keep the original top-level time and timezone keys for assistant clients.
            primary = data.pop("primary")
            return json.dumps({**primary, **data})
        return str(text)
