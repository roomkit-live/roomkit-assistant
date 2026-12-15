"""Private local clock context for realtime sessions and individual AI turns."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from roomkit_assistant.clock_tools import ClockTools

logger = logging.getLogger(__name__)


def _session_clock(engine: Any) -> ClockTools | None:
    clocks: ClockTools | None = engine._services.clocks
    if clocks is None or engine.in_call or engine._event_started:
        return None
    if not all(
        clocks.enabled(name, engine._disabled_tools)
        for name in ("get_current_time", "get_date_info")
    ):
        return None
    return clocks


async def _local_stamp(clocks: ClockTools) -> str:
    reading = await clocks.local_time()
    day = date.fromisoformat(reading["date"])
    return (
        f"{day:%A %Y-%m-%d} {reading['time'][:5]} "
        f"({reading['timezone']}, UTC{reading['utc_offset']})"
    )


async def realtime_clock_note(engine: Any) -> str:
    """Live providers have a session prompt and no per-turn AI message hook."""
    clocks = _session_clock(engine)
    if clocks is None:
        return ""
    try:
        stamp = await _local_stamp(clocks)
    except Exception:
        logger.debug("Could not read the local clock at session start")
        return ""
    return (
        f"User's local time at session start: {stamp}. "
        "Use local dates for today and tomorrow. For a fresh reading use get_current_time."
    )


def register_clock_context(session: Any, engine: Any) -> None:
    """Only the active text or voice channel receives notes from its own clock."""
    from roomkit import HookResult, add_turn_note
    from roomkit.models import HookExecution, HookTrigger

    clocks = _session_clock(engine)
    if clocks is None:
        return

    @session.hook(HookTrigger.BEFORE_AI_GENERATION, HookExecution.SYNC, name="local_clock")
    async def local_clock(event: Any, context: Any) -> Any:
        room_id = getattr(getattr(context, "room", None), "id", None)
        if not room_id or room_id != engine._room_id or engine._services.clocks is not clocks:
            return HookResult.allow()
        try:
            note = (
                f"Local time now: {await _local_stamp(clocks)}. "
                "For a clock or calendar display, use the corresponding tool."
            )
            ai = event.ai_context
            ai.messages = add_turn_note(ai.messages, note)
        except Exception:
            # A clock failure must not block an unrelated conversation.
            logger.debug("Could not refresh the clock for this turn")
        return HookResult.allow()
