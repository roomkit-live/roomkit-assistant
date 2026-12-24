"""Home status uses just one read method on a separately selected HTTP server."""

import asyncio
import json

import pytest

from roomkit_assistant import home_sources
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.home_sources import LIVE_CONTEXT, PROVIDER, SERVER
from roomkit_assistant.home_tools import NAME, HomeService
from roomkit_assistant.toolset import SESSION_TOOLS
from roomkit_assistant.widgets.main_window import MainWindow
from roomkit_assistant.widgets.settings.tools_page import ToolsPage

pytest.importorskip("roomkit_tools.home")

HUB = {
    "name": "Hubitat Office",
    "id": "saved-id",
    "url": "https://hub.invalid/mcp",
    "enabled": False,
    "transport": "streamable_http",
}
SETTINGS = {PROVIDER: "hubitat", SERVER: HUB["id"], "mcp_servers": json.dumps([HUB])}


@pytest.fixture
def hub(monkeypatch):
    class Manager:
        calls = []
        closed = 0
        online = True

        def __init__(self, configs, *, standby):
            assert standby and len(configs) == 1
            assert configs[0]["url"] == HUB["url"]
            assert not configs[0]["skills"] and not configs[0]["instructions"]

        async def connect_all(self):
            pass

        def get_tool_server(self, name):
            assert name == LIVE_CONTEXT
            return "My hub" if self.online else None

        async def handle_tool_call(self, name, args):
            assert name == "hubitat_get_live_context"
            self.calls.append(args)
            if args.get("query") == "broken":
                raise RuntimeError("private diagnostic")
            rows = (
                []
                if args.get("room") == "Empty"
                else [
                    {
                        "displayName": "Desk lamp",
                        "roomName": "Office",
                        "status": "ACTIVE",
                        "deviceNetworkId": "internal-id",
                        "attributes": [
                            {"name": "switch", "value": "on"},
                            {"name": "level", "value": "50", "unit": "%"},
                            {"name": "private", "value": "secret"},
                        ],
                    },
                    {
                        "label": "Desk strip",
                        "status": "INACTIVE",
                        "attributes": [{"name": "switch", "value": "off"}],
                    },
                ]
            )
            return json.dumps({"result": json.dumps({"devices": rows})})

        async def close_all(self):
            Manager.closed += 1

    monkeypatch.setattr(home_sources, "MCPManager", Manager)
    return Manager


def test_explicit_selection_is_independent_of_general_mcp(qtbot):
    unrelated = dict(HUB, name="Hugging Face", id="other", url="https://example.com/hubitat")
    settings = {"mcp_servers": json.dumps([unrelated, HUB])}
    assert HomeService.create(settings) is None
    assert HomeService.create({**settings, PROVIDER: "hubitat", SERVER: "other"}) is None
    page = ToolsPage(settings)
    qtbot.addWidget(page)
    menu = page.home.server
    assert menu.isEnabled()
    assert [menu.itemText(i) for i in range(menu.count())] == ["Not connected", HUB["name"]]
    assert page.home.warning.isHidden()
    assert page.get_settings()[SERVER] == ""
    menu.setCurrentIndex(1)
    assert page.home.warning.isHidden()
    selected = page.get_settings()
    assert selected[PROVIDER] == "hubitat" and selected[SERVER] == HUB["id"]
    assert "mcp_servers" not in selected
    page.toggles[NAME].click()
    assert menu.isEnabled() and not page.home.control.isChecked()
    page.toggles[NAME].click()
    menu.setCurrentIndex(0)
    assert page.home.get_settings() == {PROVIDER: "", SERVER: "", "home_control_grant": ""}


def test_invalid_or_ambiguous_servers_are_unavailable():
    for configs in (
        [HUB, HUB],
        [HUB, dict(HUB, name="Another service")],
        [dict(HUB, name="NotHubitat")],
        [dict(HUB, transport="stdio")],
        [dict(HUB, url="file:///tmp")],
        [],
    ):
        assert HomeService.create({**SETTINGS, "mcp_servers": json.dumps(configs)}) is None


async def test_private_reads_show_real_states_and_clear_empty_matches(qtbot, hub):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window._header.assistant.click()
    engine = window._engine
    rows = []
    engine.tool_started.connect(lambda call: rows.append(call.arguments_json))
    engine.tool_finished.connect(lambda result: rows.append(result.text))
    try:
        tools = await engine._setup_tools(SETTINGS)
        builtin = {t["name"]: t for t in tools.builtin}
        assert NAME in SESSION_TOOLS and NAME in builtin and not hub.calls
        assert LIVE_CONTEXT not in {t["name"] for t in tools.all}
        assert "home" not in builtin["show_card"]["parameters"]["properties"]["type"]["enum"]
        assert "hub.invalid" not in str(builtin[NAME])
        engine._set_state(EngineState.ACTIVE)
        output = await engine._handle_tool_call(
            NAME, {"room": "Office", "category": "light", "only_on": False}
        )
        assert "internal-id" not in output and "secret" not in output
        assert hub.calls[0]["capability"] == "Light" and hub.calls[0]["room"] == "Office"
        assert "onlyOn" not in hub.calls[0]
        deck = window.assistant_mode.home.carousel
        card = deck.cards["card:home"]
        assert card.data.source == "Hubitat" and card.data.items[0].value == "on"
        assert card.data.items[1].value == "off (stale)"
        card.rows[0].click()
        assert card.expanded == 0 and not card.grab().isNull()
        assert all(s not in str(rows) for s in ("Office", "Desk", "level", "secret"))
        denied = await engine._handle_tool_call(
            "show_card", {"type": "home", "data": {"title": "Fake"}}
        )
        assert "get_home_status" in denied
        await engine._handle_tool_call(NAME, {"room": "Empty"})
        assert deck.cards["card:home"] is card and card.data.items == [] and card.expanded is None
        assert hub.closed == 2
        engine._set_state(EngineState.IDLE)
        assert not deck.cards
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


@pytest.mark.parametrize("case", ["off", "missing", "event", "joined"])
async def test_no_background_or_unconfigured_access(hub, case):
    engine = Engine()
    settings = SETTINGS.copy()
    if case == "off":
        settings["disabled_tools"] = json.dumps([NAME])
    if case == "missing":
        settings[SERVER] = "deleted"
    if case == "event":
        engine._event_started = True
    if case == "joined":
        engine._call_apps = [("app", "call")]
    try:
        tools = await engine._setup_tools(settings)
        engine._set_state(EngineState.ACTIVE)
        assert NAME not in {t["name"] for t in tools.builtin}
        assert "error" in await engine._handle_tool_call(NAME, {})
        assert not hub.calls
    finally:
        engine._call_apps = []
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


async def test_bad_filter_missing_method_and_errors_do_not_leak(hub):
    service = HomeService.create(SETTINGS)
    assert service is not None
    result, card = await service.call(NAME, {"command": "on"})
    assert not hub.calls and card is None and "error" in result
    result, card = await service.call(NAME, {"device": "broken"})
    assert card is None and "error" in result and "private" not in result
    hub.online = False
    result, card = await service.call(NAME, {})
    assert card is None and "error" in result and len(hub.calls) == 1 and hub.closed == 2


async def test_overlapping_reads_only_refresh_the_latest(hub, monkeypatch):
    original = hub.handle_tool_call
    release = asyncio.Event()
    started = asyncio.Event()

    async def delayed(self, name, args):
        if args.get("room") == "Office":
            started.set()
            await release.wait()
        return await original(self, name, args)

    monkeypatch.setattr(hub, "handle_tool_call", delayed)
    service = HomeService.create(SETTINGS)
    first = asyncio.create_task(service.call(NAME, {"room": "Office"}))
    await asyncio.wait_for(started.wait(), 1)
    _, card = await service.call(NAME, {"room": "Empty"})
    release.set()
    assert card.title == "Empty" and (await first)[1] is None


def test_incomplete_home_connection_guidance_is_private(qtbot):
    engine = Engine()
    incomplete = {**SETTINGS, SERVER: ""}
    for key in ("", "deleted"):
        settings = {**SETTINGS, SERVER: key}
        page = ToolsPage(settings)
        qtbot.addWidget(page)
        assert not page.home.warning.isHidden()
        assert HomeService.create(settings) is None
        prompt = engine._compose_session_prompt(settings)
        assert "Smart home → Connection" in prompt
        assert HUB["url"] not in prompt and HUB["name"] not in prompt
        page.toggles[NAME].click()
        assert page.home.warning.isHidden()
    for settings in (
        SETTINGS,
        {**incomplete, PROVIDER: ""},
        {**incomplete, "disabled_tools": json.dumps([NAME])},
    ):
        assert "Smart home → Connection" not in engine._compose_session_prompt(settings)
    waiting = {**incomplete, "join_call": True}  # on, with no call to join
    assert "Smart home → Connection" in engine._compose_session_prompt(waiting)
    engine._call_apps = [("com.example.meet", "Meet")]
    assert "Smart home → Connection" not in engine._compose_session_prompt(waiting)
    engine._call_apps = []
    engine._event_started = True
    assert "Smart home → Connection" not in engine._compose_session_prompt(incomplete)


def test_saved_read_only_connection_survives_settings_reopen(qtbot):
    from roomkit_assistant.settings import load_settings, save_settings
    from roomkit_assistant.widgets.settings.panel import SettingsPanel

    save_settings({**SETTINGS, SERVER: ""})
    first = SettingsPanel()
    qtbot.addWidget(first)
    controls = first.page("tools_skills").tools.home
    assert not controls.warning.isHidden()
    controls.server.setCurrentIndex(controls.server.findData(HUB["id"]))
    first.reject()
    saved = load_settings()
    assert saved[PROVIDER] == "hubitat" and saved[SERVER] == HUB["id"]
    assert not json.loads(saved["mcp_servers"])[0]["enabled"]
    assert HomeService.create(saved) is not None
    second = SettingsPanel()
    qtbot.addWidget(second)
    restored = second.page("tools_skills").tools.home
    assert restored.warning.isHidden()
    assert restored.server.currentData() == HUB["id"]
