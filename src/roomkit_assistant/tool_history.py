"""Project tool activity into saved chat rows, independently of the provider response."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from roomkit_assistant.account_config import RESERVED
from roomkit_assistant.cards.tools import CONTROL_ACTIONS, MODELS
from roomkit_assistant.checklist_tools import ACTIONS as CHECKLIST_ACTIONS
from roomkit_assistant.recipe_tools import ACTIONS as RECIPE_ACTIONS
from roomkit_assistant.tool_catalog import NETWORK_TOOL_NAMES, PHONE_TOOLS, VIEW_TOOLS
from roomkit_assistant.tool_events import ToolCall, ToolResult

# These names are stable across changes to the labels and groups in Settings.
_PRIVATE = frozenset(
    {
        *PHONE_TOOLS,
        *NETWORK_TOOL_NAMES,
        "get_agenda",
        "get_reminders",
        "get_home_status",
        "control_home_device",
        "get_route",
        "list_notifications",
        "manage_watches",
        "manage_automations",
        "manage_checklist",
        "manage_recipe",
        "show_card",
        *VIEW_TOOLS,
        "get_desktop_context",
        "task_progress",
    }
)


def _private(name: str) -> bool:
    return name in _PRIVATE or name.startswith(RESERVED)


def _arguments(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "telephony_send_dtmf":
        return {"digits": "[redacted]"}
    if name == "show_card":
        kind = arguments.get("type")
        recorded = (
            {"type": kind} if isinstance(kind, str) and (kind == "music" or kind in MODELS) else {}
        )
        if arguments.get("action") in CONTROL_ACTIONS:
            recorded["action"] = arguments["action"]
        return recorded
    if name in ("manage_recipe", "manage_checklist"):
        allowed = RECIPE_ACTIONS if name == "manage_recipe" else CHECKLIST_ACTIONS
        action = arguments.get("action")
        return {"action": action} if action in allowed else {}
    return {} if _private(name) else arguments


def start_row(
    name: str, arguments: dict[str, Any], intent: str, app: dict[str, str] | None
) -> ToolCall:
    return ToolCall(
        id=uuid4().hex,
        name=name,
        arguments_json=json.dumps(_arguments(name, arguments), ensure_ascii=False),
        resource_uri=app["uri"] if app else "",
        server_name=app["server"] if app else "",
        intent="" if _private(name) else intent,
    )


def failure_row(call: ToolCall, error: Exception) -> ToolResult:
    message = "Tool call failed." if _private(call.name) else str(error)
    return ToolResult(call.id, "failed", json.dumps({"error": message}))


def _summary(name: str, body: dict, failed: bool, text: str) -> str:
    if not _private(name):
        return text
    if failed:
        return '{"error":"Tool call failed."}'
    if name.startswith(RESERVED):
        return '{"status":"Completed"}'
    if name in ("get_agenda", "get_reminders", "get_home_status", "list_notifications"):
        return '{"status":"Checked"}'
    if name == "control_home_device":
        status = "Confirmed" if body.get("confirmed") is True else "Not confirmed"
        return json.dumps({"status": status})
    if name == "get_route":
        return '{"status": "Route calculated"}'
    if name == "get_desktop_context":
        return '{"status":"Desktop context checked"}'
    if name in NETWORK_TOOL_NAMES:
        return '{"status":"Local network checked"}'
    if name in {"manage_watches", "manage_automations"}:
        return (
            '{"status":"Approval requested"}'
            if body.get("approval_required")
            else '{"status":"Checked"}'
        )
    if name == "task_progress":
        return '{"status":"Task progress checked"}'
    fields: tuple[str, ...]
    if name == "manage_recipe":
        fields = ("step", "step_count", "display")
    elif name in ("show_card", "manage_checklist"):
        fields = (
            "type",
            "action",
            "changed",
            "item_count",
            "checked_count",
            "page",
            "pages",
            "display",
            "visible",
            "count",
            "checked",
            "remaining",
            "total",
            "shown",
            "status",
            "ok",
        )
    else:
        fields = (
            "status",
            "connected",
            "recipient_turns",
            "service",
            "owner_approved",
            "delivery_confirmed",
        )
    return json.dumps(
        {key: body[key] for key in fields if isinstance(body.get(key), (str, int, float))}
    )


def finish_row(call: ToolCall, output: str | list[Any]) -> tuple[ToolResult, str | None]:
    """A pending outbound call gets its final row from the phone report."""
    text = (
        output
        if isinstance(output, str)
        else "\n".join(str(part.text) for part in output if getattr(part, "text", None))
    )
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError):
        parsed = None
    body = parsed if isinstance(parsed, dict) else {}
    failed = bool(body.get("error"))
    pending = None
    if (
        call.name == "telephony_call"
        and body.get("outcome_pending") is True
        and isinstance(body.get("call_id"), str)
    ):
        pending = body["call_id"]
    return ToolResult(
        call.id, "failed" if failed else "completed", _summary(call.name, body, failed, text)
    ), pending
