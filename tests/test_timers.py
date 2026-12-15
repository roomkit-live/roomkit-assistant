"""The desktop owns notifications. Voice and buttons address the same logical IDs."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from roomkit import ToolFailedError, ToolRefusedError
from roomkit.tools.context import ToolCallContext, tool_turn_context

from roomkit_assistant.cards.timer import service, tools
from roomkit_assistant.cards.timer.model import clock
from roomkit_assistant.cards.timer.service import TimerService
from roomkit_assistant.toolset import SESSION_TOOLS, ToolSet


@pytest.fixture
def timers(monkeypatch, qapp):
    monkeypatch.setattr(service, "time", lambda: 1000)
    monkeypatch.setattr(tools, "native", AsyncMock())
    return TimerService()


def alarm(key, seconds=120):
    return "started", {"runs_in": "host", "seconds": seconds, "id": key, "label": "Tea"}


def test_countdown_format_and_task_exclusion():
    assert [clock(n) for n in (0, 59, 3600, 86400)] == ["00:00", "00:59", "1:00:00", "24:00:00"]
    assert tools.NATIVE | tools.ACTIONS <= SESSION_TOOLS


async def test_gemini_live_and_voice_channel_share_timer_controls():
    from roomkit.providers.gemini.realtime_config import build_live_config

    toolset = ToolSet(builtin=tools.TOOLS, cli=[], mcp=[])
    gemini = build_live_config("gemini-3.8-live", tools=toolset.all)
    voice = await toolset.turn_config()(None, None)
    controls = {tool.name: tool.description for tool in voice.tools}
    assert controls.keys() == tools.ACTIONS
    assert controls == {
        tool.name: tool.description
        for group in gemini.tools
        for tool in group.function_declarations
    }
    assert all(tools.RESULT_GUIDANCE in description for description in controls.values())


async def test_structured_timer_bridge_works_outside_an_agent_turn(monkeypatch):
    from roomkit.tools.context import current_tool_call

    async def desktop(name, args):
        current_tool_call().structured_content = {"data": alarm(1)[1]}
        return "Opaque model-facing text"

    monkeypatch.setattr(tools.desktop_tools, "call_desktop_tool", desktop)
    text, data = await tools.native("timer_start", {"seconds": 120})
    assert data["id"] == 1 and text == "Opaque model-facing text"
    assert current_tool_call() is None


async def test_pause_disarms_and_resume_rebinds_without_leaking_the_new_id(timers, monkeypatch):
    tools.native.side_effect = [
        alarm(10),
        ("cancel", {"cancelled": {"remaining_seconds": 81}}),
        ("none", {"timers": []}),
        alarm(11, 81),
        ("active", {"timers": [{"id": 11, "remaining_seconds": 81, "seconds": 81}]}),
        ("cancel", {}),
    ]
    changed, removed = [], []
    timers.updated.connect(changed.append)
    timers.removed.connect(removed.append)
    await timers.call("timer_start", {"seconds": 120})
    await timers.call("timer_pause", {"id": 10})
    assert changed[-1].paused and changed[-1].remaining(99999) == 81
    monkeypatch.setattr(service, "time", lambda: 5000)
    assert json.loads(await timers.call("timer_list", {}))["timers"][0]["paused"]
    await timers.call("timer_resume", {})
    assert tools.native.await_args.args == ("timer_start", {"seconds": 81, "label": "Tea"})
    assert changed[-1].id == 10 and changed[-1].remaining(5010) == 71
    with tool_turn_context(call=ToolCallContext()) as _:
        from roomkit.tools.context import current_tool_call

        data = json.loads(await timers.call("timer_list", {}))
        assert current_tool_call().structured_content == {"data": data}
    assert data["timers"] == [
        {"id": 10, "seconds": 120, "remaining_seconds": 81, "label": "Tea", "paused": False}
    ]
    await timers.call("timer_cancel", {"id": 10})
    assert tools.native.await_args.args == ("timer_cancel", {"id": 11})
    assert removed == [10]


async def test_ambiguous_targets_and_concurrent_pause_are_safe(timers):
    tools.native.side_effect = [
        alarm(1),
        alarm(2),
        ("cancel", {"cancelled": {"remaining_seconds": 74}}),
    ]
    await timers.call("timer_start", {"seconds": 120})
    await timers.call("timer_start", {"seconds": 120})
    for args in ({}, {"id": True}, {"id": 98}):
        with pytest.raises(ToolRefusedError):
            await timers.call("timer_cancel", args)
    attempts = await asyncio.gather(
        timers.call("timer_pause", {"id": 1}),
        timers.call("timer_pause", {"id": 1}),
        return_exceptions=True,
    )
    assert sum(isinstance(result, ToolRefusedError) for result in attempts) == 1
    assert tools.native.await_args.args == ("timer_cancel", {"id": 1})
    with pytest.raises(ToolRefusedError):
        await timers.call("timer_cancel", {})
    await timers.call("timer_cancel", {"id": 1})
    assert tools.native.await_count == 3


async def test_failed_resume_leaves_remaining_time_and_can_be_retried(timers):
    tools.native.side_effect = [
        alarm(9),
        ("cancel", {"cancelled": {"remaining_seconds": 14}}),
        ToolFailedError("unavailable"),
        alarm(12, 14),
    ]
    updates = []
    timers.updated.connect(updates.append)
    await timers.call("timer_start", {"seconds": 120})
    await timers.call("timer_pause", {})
    with pytest.raises(ToolFailedError):
        await timers.call("timer_resume", {})
    assert updates[-1].paused
    await timers.call("timer_resume", {})
    assert updates[-1].remaining(1000) == 14 and not updates[-1].paused


async def test_no_phantom_card_for_external_or_expired_alarm(timers, monkeypatch):
    tools.native.side_effect = [
        ("Clock", {"runs_in": "system", "id": None, "seconds": 60}),
        alarm(3, 60),
    ]
    shown = []
    timers.updated.connect(shown.append)
    assert await timers.call("timer_start", {"seconds": 60}) == "Clock"
    assert not shown
    await timers.call("timer_start", {"seconds": 60})
    assert shown[-1].remaining(1059.9) == 1
    monkeypatch.setattr(service, "time", lambda: 1061)
    with pytest.raises(ToolRefusedError):
        await timers.call("timer_pause", {})
    assert tools.native.await_count == 2
