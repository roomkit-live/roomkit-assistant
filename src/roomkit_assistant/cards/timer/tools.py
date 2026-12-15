"""Timer tool declarations and the typed bridge to roomkit-tools."""

from __future__ import annotations

from typing import Any

from roomkit_assistant import desktop_tools

NATIVE = frozenset({"timer_start", "timer_list", "timer_cancel"})
ACTIONS = frozenset({"timer_pause", "timer_resume"})
RESULT_GUIDANCE = "Confirm only after the tool succeeds. Include the remaining time if returned."
TOOLS = [
    {
        "type": "function",
        "name": name,
        "description": (
            f"{description} Omit id for a single timer. For several, use timer_list to "
            f"identify the requested timer. {RESULT_GUIDANCE}"
        ),
        "parameters": {
            "type": "object",
            "properties": {"id": {"type": "integer"}},
            "additionalProperties": False,
        },
    }
    for name, description in (
        ("timer_pause", "Pause a running timer without resetting it."),
        ("timer_resume", "Resume a paused timer from where it stopped."),
    )
]


def enabled(name: str, off: frozenset[str]) -> bool:
    if name in off:
        return False
    if name in ACTIONS:
        # A paused alarm must be restartable.
        required = {"timer_cancel", "timer_start"}
        if name == "timer_pause" and "timer_resume" in off:
            return False
        return not required.intersection(off) and all(desktop_tools.serves(t) for t in required)
    return name in NATIVE and desktop_tools.serves(name)


async def native(name: str, arguments: dict) -> tuple[str, dict[str, Any]]:
    """Read the adapter's structured data even on a button click outside a model turn."""
    from roomkit import ToolFailedError
    from roomkit.tools.context import ToolCallContext, tool_turn_context

    call = ToolCallContext()
    with tool_turn_context(call=call):
        text = await desktop_tools.call_desktop_tool(name, arguments)
    data = (call.structured_content or {}).get("data")
    if not isinstance(text, str) or not isinstance(data, dict):
        raise ToolFailedError("The desktop did not report a timer result.")
    return text, data
