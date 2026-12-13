"""Forward a user-requested instruction to an existing task in this conversation."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from roomkit_assistant.engine_tools import ToolMixin

logger = logging.getLogger(__name__)

STEER_TOOL = {
    "name": "steer_task",
    "description": (
        "Send one additional instruction to an already running task in this conversation, "
        "only when the user explicitly asks. Use the exact task_id from its start or "
        "task_progress. Ask which task if ambiguous. This cannot approve a pending action, "
        "cancel a task or start a new one. Never retry automatically."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "description": "ID of the active task."},
            "message": {"type": "string", "description": "The user's additional instruction."},
        },
        "required": ["task_id", "message"],
        "additionalProperties": False,
    },
}

_ERRORS = {
    "inactive": "No active turn for this task here. No new task was started.",
    "unsupported": "This agent does not support instructions during a task.",
    "unconfirmed": "Delivery could not be confirmed. Do not resend automatically.",
}


async def steer_task(engine: ToolMixin, arguments: dict[str, Any]) -> str:
    from roomkit.models import InjectMessage
    from roomkit.tools.context import current_tool_room_id

    room = current_tool_room_id()
    if engine.in_call or not room or room != engine._room_id or engine._kit is None:
        return '{"error": "Task steering unavailable in this conversation."}'
    task_id, message = arguments.get("task_id"), arguments.get("message")
    if not isinstance(task_id, str) or not task_id.strip():
        return '{"error": "Specify the exact ID of one running task."}'
    if not isinstance(message, str) or not message.strip():
        return '{"error": "Specify the additional instruction."}'
    target = engine._task_progress.target(room, task_id)
    status = "inactive"
    if target:
        child, channel = target
        try:
            async with asyncio.timeout(10):
                if channel.startswith("acp-"):
                    if engine._acp is not None:
                        status = await engine._acp.steer(room, task_id, message.strip())
                else:
                    reached = await engine._kit.steer(
                        child, channel, InjectMessage(content=message.strip())
                    )
                    if reached:
                        status = "queued"
        except Exception as exc:
            # A disconnected worker may already have received the message.
            # Neither echo the adapter error nor repeat a possibly successful send.
            logger.warning("Could not confirm task instruction delivery (%s)", type(exc).__name__)
            status = "unconfirmed"
    result = {"task_id": task_id, "status": status}
    if status in _ERRORS:
        result["error"] = _ERRORS[status]
    return json.dumps(result)
