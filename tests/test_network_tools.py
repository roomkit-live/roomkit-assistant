"""Real RoomKit tool wrappers over a fake local network. Never send packets."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from roomkit.core.exceptions import ToolRefusedError
from roomkit.providers.ai import AIResponse, AIToolCall, MockAIProvider
from roomkit.tools.context import current_tool_call
from roomkit.voice.realtime import MockRealtimeProvider, MockRealtimeTransport
from roomkit_tools import NetworkBackend

from roomkit_assistant import network_tools
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_realtime import _RealtimeMedia
from roomkit_assistant.settings import save_settings
from roomkit_assistant.toolset import reachable_mcp_tools

ENABLED = {network_tools.SETTING: True, "conversation_memory": False, "tool_search_mode": "off"}
NAMES = set(network_tools.NETWORK_TOOL_NAMES)


class Home(NetworkBackend):
    def __init__(self):
        self.calls = []
        self.context = None
        self.ready = asyncio.Event()
        self.ready.set()

    async def list_devices(self, arguments):
        self.calls.append("devices")
        self.context = current_tool_call()
        await self.ready.wait()
        return {"text": 'Speaker "Kitchen" at 192.0.2.10', "data": {"devices": []}}

    async def check(self, arguments):
        self.calls.append("check")
        return {"text": "No announced issues.", "data": {"findings": []}}


@pytest.fixture
def home(monkeypatch):
    home = Home()

    def create(**kwargs):
        assert kwargs == {"probe_devices": False}
        return home

    monkeypatch.setattr(network_tools, "LocalNetwork", create)
    return home


@pytest.fixture
async def engine(qapp, monkeypatch):
    engine = Engine()
    monkeypatch.setattr(engine, "_finalize_event_loop", AsyncMock())
    monkeypatch.setattr(
        "roomkit_assistant.session_tools.SessionTools.install_files_and_web",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr("roomkit_assistant.engine.desktop_tools", lambda: [])
    yield engine
    await engine.shutdown()


async def test_events_never_enable_tools_and_tasks_never_inherit_them(engine, home):
    off = await engine._setup_tools({"network_events": True})
    assert NAMES.isdisjoint(t["name"] for t in off.all)
    assert "Unknown tool" in await engine._dispatch_tool_call("network_devices", {})
    assert not reachable_mcp_tools([], [], [{"name": n} for n in NAMES])[0]
    tools = await engine._setup_tools(ENABLED)
    assert {t["name"] for t in tools.builtin} >= NAMES
    task = SimpleNamespace(room=SimpleNamespace(metadata={"task_id": "t"}))
    turn = await tools.turn_config()(None, task)
    assert NAMES.isdisjoint(t.name for t in turn.tools)
    save_settings(ENABLED)
    assert "Unknown tool" in await engine._dispatch_tool_call("network_devices", {})
    assert not home.calls
    engine._forget_session()
    assert not engine._services.network


async def test_text_turn_runs_a_real_tool_and_keeps_device_details_out_of_rows(
    engine, home, monkeypatch
):
    model = MockAIProvider(
        ai_responses=[
            AIResponse(
                content="",
                tool_calls=[AIToolCall(id="one", name="network_devices", arguments={})],
            ),
            AIResponse(content="I found a speaker."),
        ]
    )
    monkeypatch.setattr("roomkit_assistant.text_chat.is_available", lambda _: True)
    monkeypatch.setattr("roomkit_assistant.engine_text.create_ai_provider", lambda *a, **k: model)
    settings = {**ENABLED, "vc_llm_provider": "anthropic", "disabled_tools": '["network_check"]'}
    save_settings(settings)
    results = []
    engine.tool_finished.connect(results.append)
    await engine.start(
        {**settings, "anthropic_api_key": "test-only"}, text="Which devices are here?"
    )
    assert home.calls == ["devices"]
    assert home.context is not None and home.context.structured_content is None
    assert {t.name for t in model.calls[0].tools} & NAMES == {"network_devices"}
    assert "Kitchen" in str(model.calls[-1].messages)
    assert len(results) == 1 and results[0].status == "completed"
    assert "Kitchen" not in str(results) and "192.0.2.10" not in str(results)


@pytest.mark.parametrize("joined", [True, False])
async def test_realtime_only_serves_network_tools_in_personal_live(
    engine, home, monkeypatch, joined
):
    provider = MockRealtimeProvider()
    media = _RealtimeMedia(provider, "test", "test", MockRealtimeTransport(), None, None, 24000)
    monkeypatch.setattr(engine, "_build_realtime_media", lambda *args: media)
    monkeypatch.setattr(
        "roomkit_assistant.call_mode.find_call", lambda _: [("call", "Call")] if joined else []
    )
    save_settings(ENABLED)
    await engine.start({**ENABLED, "provider": "gemini"})
    tools = next(c.args["tools"] for c in provider.calls if c.method == "connect")
    offered = {t["name"] for t in tools} & NAMES
    if joined:
        assert not offered and not home.calls
        return
    assert offered == NAMES
    await provider.simulate_tool_call(engine._session, "check", "network_check", {})
    async with asyncio.timeout(3):
        while not provider.tool_results:
            await asyncio.sleep(0)
    assert home.calls == ["check"]
    assert "No announced issues" in provider.tool_results[-1][2]


async def test_no_targets_or_extra_options_and_revocation_during_a_call(engine, home, monkeypatch):
    save_settings(ENABLED)
    await engine._setup_tools(ENABLED)
    monkeypatch.setattr("roomkit.tools.context.current_tool_room_id", lambda: engine._room_id)
    with pytest.raises(ToolRefusedError):
        await engine._dispatch_tool_call("network_check", {"extra": True})
    assert not home.calls
    home.ready.clear()
    pending = asyncio.create_task(engine._dispatch_tool_call("network_devices", {}))
    async with asyncio.timeout(3):
        while not home.calls:
            await asyncio.sleep(0)
    save_settings({network_tools.SETTING: False})
    home.ready.set()
    assert "Network access ended" in await pending
    assert "Unknown tool" in await engine._dispatch_tool_call("network_check", {})
    assert home.calls == ["devices"]
