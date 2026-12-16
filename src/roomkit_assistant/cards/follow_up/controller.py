"""Send local decisions and requested search outcomes to the originating conversation."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from roomkit_assistant.cards.follow_up.model import FollowUpCard
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.skill_tasks.model import TaskReview

if TYPE_CHECKING:
    from roomkit_assistant.engine import Engine
    from roomkit_assistant.skill_tasks.store import Row

logger = logging.getLogger(__name__)

_SAVED = {
    "create": "Follow-up started.",
    "update": "Follow-up updated.",
    "check_now": "Extra check requested.",
    "pause": "Follow-up paused.",
    "resume": "Follow-up resumed.",
    "remove": "Follow-up removed.",
}
_TASK_SAVED = {
    "create": "Scheduled skill approved. Checking now…",
    "update": "Scheduled skill updated.",
    "run_now": "Checking now…",
    "pause": "Schedule paused.",
    "resume": "Schedule resumed.",
    "remove": "Schedule removed.",
}
_UNSAVED = {
    "cancelled": "Change cancelled.",
    "storage_error": "Local storage error. Could not confirm the change. Check Automations.",
    "failed": "Could not confirm the change. Check Automations.",
    "stale": "Follow-up changed during review. Check Automations.",
}


def reviewed(
    engine: Engine,
    card: FollowUpCard | TaskReview,
    outcome: str,
    report: asyncio.Future[Row] | None = None,
) -> None:
    services = engine._services
    if isinstance(card, TaskReview):
        if services.task_review is not card:
            return
        services.task_review = None
        tool, key, saved = "manage_automations", f"automation_id {card.key}", _TASK_SAVED
    else:
        if services.watch_review is not card or card.action not in _SAVED:
            return
        services.watch_review = None
        tool, key, saved = "manage_watches", f"watch_id {card.key[:12]}", _SAVED
    room = engine.room_id
    session = engine._session

    def current() -> bool:
        return (
            engine._services is services
            and engine.room_id == room
            and engine._session is session
            and not engine.in_call
            and not engine._event_started
            and tool not in engine.disabled_tools
            and "show_card" not in engine.disabled_tools
            and (
                engine.state == EngineState.ACTIVE
                or (engine.state == EngineState.READY and engine.text_session_open)
            )
        )

    if not current():
        return
    message = saved[card.action] if outcome == "approved" else _UNSAVED[outcome]
    if report is None:
        engine.session_notice.emit(message)
    if not engine._kit or (not engine.is_text and not session):
        return

    # Only host-defined facts enter an instruction. Never include the label,
    # URL, measurement, unit or any content returned by the website.
    instruction = (
        f"Local review of {tool} ({card.action}, {key}): "
        f"{outcome}. {message} Briefly acknowledge this decision in the user's language. "
        "Do not repeat the request or infer a reading from approval."
    )

    async def deliver(text: str) -> None:
        if not current():
            return
        realtime = not engine.is_text and engine._ai_channel is None
        try:
            result = await engine._kit.deliver(
                room,
                text,
                channel_id="text" if engine.is_text else "voice",
                addressed_to=None if realtime else ["ai"],
                session_id=session.id if realtime else None,
                strategy="immediate" if engine.is_text else "wait_for_idle",
                instruction=True,
            )
            if result.status in ("sent", "queued", "unknown"):
                return
        except Exception as exc:
            logger.debug("Follow-up delivery failed (%s)", type(exc).__name__)
        if current():
            engine.session_notice.emit("Could not notify the assistant. Check Automations.")

    async def respond() -> None:
        await deliver(instruction)
        if not isinstance(card, TaskReview) or report is None or not current():
            return
        check = await report
        if not current():
            return
        # The scheduler writes this summary. Keep untrusted listing text and links
        # in tool results, never in a system instruction.
        summary = check["summary"]
        engine.session_notice.emit(summary)
        if check["success"]:
            if engine.is_text:
                services.search_reports[card.key] = check["started"]
            guidance = (
                f"Use manage_automations action=history automation_id={card.key} now. "
                f"Report only the check started at {check['started']}. "
                "For a briefing, summarize the requested sections and mention any gaps. "
                "Include direct links in text. For voice, summarize and say where to find links. "
                "If nothing matched, name the sources checked and any gaps. "
                "Limit claims to those pages. Do not start another search."
            )
        else:
            guidance = "Explain the failed check. Do not claim there were no matches or retry."
        try:
            await deliver(
                f"The requested check finished. {summary}. {guidance} "
                "Answer briefly in the user's language."
            )
        finally:
            if services.search_reports.get(card.key) == check["started"]:
                services.search_reports.pop(card.key)

    engine.create_session_task(respond(), name="follow_up_review")
