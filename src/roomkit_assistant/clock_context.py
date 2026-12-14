"""Refresh the local clock in turn notes without changing the cached system prompt."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

logger = logging.getLogger(__name__)


def register_clock_context(session: Any, engine: Any) -> None:
    """Only the active text or voice channel receives notes from its own clock."""
    from roomkit import HookResult, add_turn_note
    from roomkit.models import HookExecution, HookTrigger

    clocks = engine._clocks
    if clocks is None or engine.in_call or engine._event_started:
        return
    if not all(
        clocks.enabled(name, engine._disabled_tools)
        for name in ("get_current_time", "get_date_info")
    ):
        return

    @session.hook(HookTrigger.BEFORE_AI_GENERATION, HookExecution.SYNC, name="local_clock")
    async def local_clock(event: Any, context: Any) -> Any:
        room_id = getattr(getattr(context, "room", None), "id", None)
        if not room_id or room_id != engine._room_id or engine._clocks is not clocks:
            return HookResult.allow()
        try:
            reading = await clocks.local_time()
            day = date.fromisoformat(reading["date"])
            note = (
                f"Local time now: {day:%A %Y-%m-%d} {reading['time'][:5]} "
                f"({reading['timezone']}, UTC{reading['utc_offset']}). "
                "For a clock or calendar display, use the corresponding tool."
            )
            ai = event.ai_context
            ai.messages = add_turn_note(ai.messages, note)
        except Exception:
            # A clock failure must not block an unrelated conversation.
            logger.debug("Could not refresh the clock for this turn")
        return HookResult.allow()
