"""Contracts between tool discovery, UI activity and the session lifecycle."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.mcp_manager import MCPManager
from roomkit_assistant.route_tools import RouteTools
from roomkit_assistant.tool_catalog import CATALOG
from roomkit_assistant.widgets.tool_activity import ToolActivity


@pytest.fixture
async def active(qapp):
    engine = Engine()
    engine._state = EngineState.ACTIVE
    yield engine
    await engine.stop()
    await engine.shutdown()


async def test_phone_failure_still_releases_all_other_resources(active):
    phone = active._clients.phone = SimpleNamespace(
        close=AsyncMock(side_effect=RuntimeError("phone"))
    )
    session = active._session_kit = SimpleNamespace(owns=lambda k: True, detach=AsyncMock())
    mcp = active._clients.mcp = SimpleNamespace(close_all=AsyncMock())
    cli = active._clients.cli = SimpleNamespace(terminate_all=Mock())
    images = active._clients.images = SimpleNamespace(close=AsyncMock())
    provider = active._clients.ai_provider = SimpleNamespace(close=AsyncMock())
    await active.stop()
    await active.stop()
    for service in (phone, images, provider):
        service.close.assert_awaited_once()
    session.detach.assert_awaited_once()
    mcp.close_all.assert_awaited_once()
    cli.terminate_all.assert_called_once()
    assert active.state == EngineState.IDLE
    assert active._session_kit is None


async def test_disabled_app_names_never_reappear_via_mcp(active, monkeypatch):
    names = [tool.name for tool in CATALOG] + ["get_date_info"]
    discovered = [{"name": name} for name in [*names, "third_party"]]
    monkeypatch.setattr(active, "_setup_mcp_tools", AsyncMock(return_value=discovered))
    tools = await active._setup_tools({"disabled_tools": names})
    assert [t["name"] for t in tools.all] == ["third_party"]


async def test_route_exception_does_not_copy_private_details_into_history(active, monkeypatch):
    calls, results = [], []
    active.tool_started.connect(calls.append)
    active.tool_finished.connect(results.append)
    failure = RuntimeError("unexpected error for TEST_ORIGIN")
    fake = SimpleNamespace(handler=AsyncMock(side_effect=failure))
    monkeypatch.setattr(RouteTools, "create", lambda settings, show: RouteTools(fake, show))
    fake.definition = {"description": "Test", "parameters": {"properties": {"mode": {}}}}
    await active._setup_tools({})
    with pytest.raises(RuntimeError) as caught:
        await active._handle_tool_call(
            "get_route", {"origin": "TEST_ORIGIN", "destination": "TEST_END"}
        )
    assert caught.value is failure
    row = SimpleNamespace(
        call=calls[0],
        result=results[0],
        app_html="",
        app_results=SimpleNamespace(snapshot=lambda: None),
    )
    assert "TEST_" not in json.dumps(ToolActivity.snapshot(row))
    assert results[0].call_id == calls[0].id and results[0].status == "failed"


async def test_excluded_mcp_app_does_not_attach_to_builtin(active, monkeypatch):
    calls = []
    active.tool_started.connect(calls.append)
    manager = active._clients.mcp = MCPManager([])
    app = SimpleNamespace(
        name="get_current_time",
        description="test",
        input_schema={},
        meta={"ui": {"resourceUri": "ui://test/main"}},
    )
    manager._register_tools(object(), [app], "Example")
    monkeypatch.setattr(active, "_setup_mcp_tools", AsyncMock(return_value=manager.get_tools()))
    tools = await active._setup_tools({})
    assert app.name in {t["name"] for t in tools.builtin}
    assert not tools.mcp
    await active._handle_tool_call(app.name, {})
    assert not calls[0].resource_uri and not calls[0].server_name


async def test_automation_prompt_does_not_offer_personal_calls(active):
    active._event_started = True
    settings = {"phone_enabled": True}
    tools = await active._setup_tools(settings)
    assert "telephony_call" not in {t["name"] for t in tools.builtin}
    assert "telephony_call" not in active._compose_session_prompt(settings)


async def test_cli_cannot_claim_an_app_name(active, monkeypatch):
    probe = AsyncMock(return_value="test")
    monkeypatch.setattr("roomkit_assistant.cli_tools.probe_help", probe)
    names = ["Get Weather", "get_route", "web_fetch", "manage_checklist"]
    tools = await active._setup_tools(
        {"cli_tools": json.dumps([{"name": name, "command": "echo"} for name in names])}
    )
    assert not tools.cli
    probe.assert_not_awaited()


async def test_retry_without_mcp_cannot_run_a_discovered_tool(active, monkeypatch):
    manager = active._clients.mcp = MCPManager([])
    app = SimpleNamespace(
        name="third_party",
        description="test",
        input_schema={},
        meta={"ui": {"resourceUri": "ui://test/main"}},
    )
    manager._register_tools(object(), [app], "Example")
    handler = AsyncMock()
    monkeypatch.setattr(manager, "handle_tool_call", handler)
    monkeypatch.setattr(active, "_setup_mcp_tools", AsyncMock(return_value=manager.get_tools()))
    tools = await active._setup_tools({})
    assert tools.offers_mcp(app.name)
    active._toolset = tools.without_mcp
    calls = []
    active.tool_started.connect(calls.append)
    result = await active._handle_tool_call(app.name, {})
    assert json.loads(result)["error"] == "Unknown tool"
    assert not calls[0].resource_uri
    handler.assert_not_awaited()


async def test_old_lookup_cannot_publish_into_a_new_session(active, monkeypatch):
    from roomkit_assistant.weather_tools import WeatherTools

    pending = asyncio.Event()
    resume = asyncio.Event()
    cards = []
    active.card_requested.connect(cards.append)

    def build(settings, display):
        async def call(name, arguments):
            pending.set()
            await resume.wait()
            display("old card")
            return "old report"

        return SimpleNamespace(call=call, definition=lambda **_: {"name": "get_weather"})

    monkeypatch.setattr(WeatherTools, "create", build)
    await active._setup_tools({})
    task = asyncio.create_task(active._handle_tool_call("get_weather", {}))
    await asyncio.wait_for(pending.wait(), 2)
    await active.stop()
    active._state = EngineState.ACTIVE
    await active._setup_tools({})
    resume.set()
    assert "error" in json.loads(await task)
    assert cards == []


@pytest.mark.parametrize("cause", [RuntimeError("PRIVATE_MARKER"), asyncio.CancelledError()])
async def test_failed_detach_prevents_kit_reuse_and_still_closes_later_services(
    active, cause, caplog
):
    active._kit_config = ("previous",)
    active._session_kit = SimpleNamespace(owns=lambda k: True, detach=AsyncMock(side_effect=cause))
    agent = active._clients.vc_agent = SimpleNamespace(
        close=AsyncMock(side_effect=ValueError("PRIVATE_MARKER"))
    )
    cli = active._clients.cli = SimpleNamespace(terminate_all=Mock())
    if isinstance(cause, asyncio.CancelledError):
        with pytest.raises(asyncio.CancelledError):
            await active.stop()
    else:
        await active.stop()
    agent.close.assert_awaited_once()
    cli.terminate_all.assert_called_once()
    assert active._kit_config is None
    assert active._session_kit is None
    assert active.state == EngineState.IDLE
    assert "voice agent (ValueError)" in caplog.text
    assert "PRIVATE_MARKER" not in caplog.text


async def test_start_failure_can_be_followed_by_a_new_session(active, monkeypatch):
    active._state = EngineState.CONNECTING
    active._clients.phone = SimpleNamespace(close=AsyncMock(side_effect=RuntimeError("failed")))
    mcp = active._clients.mcp = SimpleNamespace(close_all=AsyncMock())
    await active._fail_start("Could not connect")
    assert active.state == EngineState.ERROR
    mcp.close_all.assert_awaited_once()

    async def open_session(settings):
        assert active._clients.mcp is active._clients.phone is None
        active._set_state(EngineState.ACTIVE)

    monkeypatch.setattr(active, "_open_session", open_session)
    await active.start({})
    assert active.state == EngineState.ACTIVE
    await active.stop()
    mcp.close_all.assert_awaited_once()


async def test_replaced_image_studio_cannot_bill_or_publish_into_next_session(active):
    from roomkit import ToolRefusedError

    shown = []
    active.images_shown.connect(shown.append)
    first = SimpleNamespace(pricing=Mock())

    async def draw(*args, **kwargs):
        active._clients.images = None
        return SimpleNamespace(images=[], usage={})

    first.draw = draw
    active._clients.images = first
    with pytest.raises(ToolRefusedError):
        await active._generate_image({"prompt": "Example"})
    first.pricing.assert_not_called()
    assert not shown


async def test_cached_models_are_closed_only_on_replacement_and_shutdown(active):
    first = SimpleNamespace(close=Mock())
    second = SimpleNamespace(close=Mock())
    cache = active._model_cache
    cache.put("diarization", ("first",), first)
    active._diarization = first
    await active.stop()
    first.close.assert_not_called()
    cache.put("diarization", ("second",), second)
    first.close.assert_called_once()
    second.close.assert_not_called()
    await cache.close()
    first.close.assert_called_once()
    second.close.assert_called_once()


async def test_a_failed_channel_close_still_releases_hooks_and_invalidates_the_kit(active):
    from roomkit_assistant.session_kit import SessionKit

    kit = Mock()
    session = active._session_kit = SessionKit(kit)
    active._kit_config = ("shared",)
    good = SimpleNamespace(channel_id="first", close=AsyncMock())
    bad = SimpleNamespace(channel_id="second", close=AsyncMock(side_effect=RuntimeError("failed")))
    session.register_channel(good)
    session.register_channel(bad)
    session.hook("trigger", "sync", name="example")(Mock())
    await active.stop()
    bad.close.assert_awaited_once()
    good.close.assert_awaited_once()
    kit.hook_engine.remove_global_hook.assert_called_once_with("session:example")
    assert session.detach_failed and active._kit_config is None


@pytest.mark.parametrize(
    "fault",
    [
        "microphone",
        "voice backend",
        "tts",
        "stt",
        "voice agent",
        "LLM",
        "images",
        "MCP",
        "CLI",
        "diarization",
    ],
)
async def test_each_shutdown_failure_is_isolated_and_reported_once(active, fault, caplog):
    order = []

    def record(name):
        def release(*_args):
            order.append(name)
            if fault == name:
                raise RuntimeError("PRIVATE_MARKER")

        return release

    def client(name):
        return SimpleNamespace(close=AsyncMock(side_effect=record(name)))

    active._session = object()
    active._backend = SimpleNamespace(
        stop_listening=AsyncMock(side_effect=record("microphone")),
        disconnect=AsyncMock(side_effect=record("voice backend")),
    )
    active._session_kit = SimpleNamespace(
        owns=lambda name: True, detach=AsyncMock(side_effect=record("session"))
    )
    active._tts, active._stt = client("tts"), client("stt")
    clients = active._clients
    clients.phone, clients.vc_agent = client("phone"), client("voice agent")
    clients.ai_provider, clients.images = client("LLM"), client("images")
    clients.mcp = SimpleNamespace(close_all=AsyncMock(side_effect=record("MCP")))
    clients.cli = SimpleNamespace(terminate_all=record("CLI"))
    active._diarization = SimpleNamespace(close=record("diarization"))
    await active.stop()
    await active.stop()
    assert order == [
        "microphone",
        "voice backend",
        "tts",
        "stt",
        "phone",
        "session",
        "voice agent",
        "LLM",
        "images",
        "MCP",
        "CLI",
        "diarization",
    ]
    assert active._clients is not clients
    assert active._session_kit is active._backend is active._stt is active._tts is None
    assert caplog.text.count("Incomplete session cleanup") == 1
    assert fault in caplog.text and "PRIVATE_MARKER" not in caplog.text


@pytest.mark.parametrize("mode", ["text", "voice_channel"])
async def test_local_session_without_tools_does_not_offer_actions(active, mode):
    settings = {
        "vc_local_tools": False,
        "phone_enabled": True,
        "vc_background": True,
        "conversation_mode": mode,
    }
    active._text_request = "Hello" if mode == "text" else None
    active._toolset, skills = await active._load_conversation_tools(settings, "local")
    assert not active._toolset.all and skills is None
    prompt = active._compose_session_prompt(settings)
    for action in (
        "send_message",
        "telephony_call",
        "start_conversation_task",
        "task_progress",
        "steer_task",
    ):
        assert action not in prompt
