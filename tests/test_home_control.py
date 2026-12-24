"""Home controls require opt-in and a verified target on the selected connection."""

import asyncio
import json

import pytest
from PySide6.QtCore import QPoint, Qt

from roomkit_assistant import home_sources
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.home_control import CONTROL, GRANT, grant
from roomkit_assistant.home_sources import LIVE_CONTEXT, PROVIDER, SERVER
from roomkit_assistant.home_tools import NAME
from roomkit_assistant.widgets.main_window import MainWindow
from roomkit_assistant.widgets.settings.tools_page import ToolsPage

pytest.importorskip("roomkit_tools.home_control")

HUB = dict(
    name="Hubitat", id="a", url="https://a.invalid", transport="streamable_http", enabled=False
)
READ = {PROVIDER: "hubitat", SERVER: "a", "mcp_servers": json.dumps([HUB])}
WRITE = {**READ, GRANT: grant(HUB)}


@pytest.fixture
def hub(monkeypatch):
    class Manager:
        calls = []
        state = "on"
        level = 80
        duplicate = False
        stale = False
        interrupt = None
        fail = False
        closed = 0

        def __init__(self, configs, *, standby):
            assert len(configs) == 1 and standby
            assert configs[0]["url"] == HUB["url"]
            assert not configs[0]["skills"] and not configs[0]["instructions"]

        async def connect_all(self):
            pass

        def get_tool_server(self, name):
            return (
                "Hubitat"
                if name
                in {
                    LIVE_CONTEXT,
                    "hubitat_turn_on",
                    "hubitat_turn_off",
                    "hubitat_light_set",
                    "hubitat_room_turn_off",
                }
                else None
            )

        async def handle_tool_call(self, name, args):
            self.calls.append((name, args))
            if name != LIVE_CONTEXT:
                if self.fail:
                    raise RuntimeError("private server response")
                Manager.state = "off" if name.endswith("_off") or args.get("on") is False else "on"
                if "level" in args:
                    Manager.level = args["level"]
                return json.dumps({"result": "private response"})
            if Manager.interrupt:
                Manager.interrupt()
            row = dict(
                id=24567,
                displayName="Desk lamp",
                roomName="Office",
                disabled=False,
                capabilities=["Light", "Switch", "SwitchLevel"],
                status="INACTIVE" if self.stale else "ACTIVE",
                attributes=[
                    dict(name="switch", value=self.state),
                    dict(name="level", value=self.level),
                ],
            )
            rows = [row]
            if self.duplicate:
                rows.append(dict(row, id=220))
            elif not args.get("query"):
                rows.append(dict(row, id=312, displayName="Reading lamp"))
            return json.dumps({"result": json.dumps({"devices": rows})})

        async def close_all(self):
            Manager.closed += 1

    monkeypatch.setattr(home_sources, "MCPManager", Manager)
    return Manager


def test_selection_and_permission_are_independent_and_bound_to_the_endpoint(qtbot):
    page = ToolsPage(READ)
    qtbot.addWidget(page)
    assert page.home.control.isEnabled() and not page.home.control.isChecked()
    assert not page.get_settings()[GRANT]
    page.home.control.click()
    saved = page.get_settings()
    assert saved[GRANT] == grant(HUB)
    assert "mcp_servers" not in saved
    restored = ToolsPage({**READ, **saved})
    qtbot.addWidget(restored)
    assert restored.home.control.isChecked()
    restored.home.refresh(READ)
    assert restored.home.control.isChecked()
    restored.home.refresh({"mcp_servers": json.dumps([dict(HUB, url="https://b.invalid")])})
    assert not restored.home.control.isChecked() and not restored.get_settings()[GRANT]
    page.home.server.setCurrentIndex(0)
    assert not page.home.control.isEnabled() and not page.get_settings()[GRANT]


@pytest.mark.parametrize("joined", [True, False])
async def test_control_leaves_only_a_session_that_joined_a_call(hub, joined):
    engine = Engine()
    engine._call_apps = [("com.example.meet", "Meet")] if joined else []
    try:
        tools = await engine._setup_tools({**WRITE, "join_call": True})
        assert (CONTROL in {t["name"] for t in tools.all}) is not joined
        engine._set_state(EngineState.ACTIVE)
        if joined:
            result = await engine._handle_tool_call(CONTROL, dict(action="off", device="Lamp"))
            assert "error" in result and not hub.calls
    finally:
        engine._set_state(EngineState.IDLE)
        engine._call_apps = []
        await engine._cleanup()


@pytest.mark.parametrize(
    "settings",
    [
        READ,
        {**WRITE, GRANT: True},
        {**WRITE, "disabled_tools": [CONTROL]},
        {**WRITE, "mcp_servers": json.dumps([dict(HUB, url="https://b.invalid")])},
    ],
)
async def test_control_is_opt_in(hub, settings):
    engine = Engine()
    try:
        tools = await engine._setup_tools(settings)
        assert CONTROL not in {t["name"] for t in tools.all}
        engine._set_state(EngineState.ACTIVE)
        result = await engine._handle_tool_call(CONTROL, dict(action="off", device="Desk lamp"))
        assert "error" in result and not hub.calls
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


async def test_voice_change_uses_just_one_command_and_checks_the_result(hub):
    engine = Engine()
    rows = []
    engine.tool_started.connect(lambda call: rows.append(call.arguments_json))
    engine.tool_finished.connect(lambda result: rows.append(result.text))
    try:
        tools = await engine._setup_tools({**WRITE, "disabled_tools": [NAME]})
        names = {t["name"] for t in tools.all}
        assert CONTROL in names and NAME not in names and "hubitat_turn_off" not in names
        assert not hub.calls
        engine._set_state(EngineState.ACTIVE)
        result = await engine._handle_tool_call(
            CONTROL, dict(device="Desk lamp", action="set_level", level=50)
        )
        assert json.loads(result)["confirmed"]
        assert [n for n, _ in hub.calls] == [LIVE_CONTEXT, "hubitat_light_set", LIVE_CONTEXT]
        assert hub.calls[1][1] == {"deviceId": 24567, "level": 50, "on": True}
        assert not any(secret in str(rows) for secret in ["Desk", "Office", "24567", "level"])
        assert "private" not in result and "24567" not in result
        hub.stale = True
        result = await engine._handle_tool_call(
            CONTROL, dict(room="Office", action="off", all_lights=True)
        )
        assert hub.calls[4] == ("hubitat_room_turn_off", {"room": "Office"})
        assert [method for method, _ in hub.calls[5:]] == [LIVE_CONTEXT] * 4
        assert not json.loads(result)["confirmed"] and "stale" in result
        assert hub.closed == 2
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


async def test_duplicate_rejection_failure_and_revoked_session(hub):
    engine = Engine()
    try:
        await engine._setup_tools(WRITE)
        engine._set_state(EngineState.ACTIVE)
        change = dict(action="off", device="Desk lamp")
        hub.duplicate = True
        assert "error" in await engine._handle_tool_call(CONTROL, change)
        assert len(hub.calls) == 1
        hub.duplicate = False
        hub.fail = True
        result = await engine._handle_tool_call(CONTROL, change)
        assert "error" in result and "private" not in result and len(hub.calls) == 3
        hub.interrupt = lambda: engine._set_state(EngineState.IDLE)
        assert "error" in await engine._handle_tool_call(CONTROL, change)
        assert len(hub.calls) == 4 and hub.closed == 3
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


async def test_touch_updates_the_row_once_and_rejects_old_targets(qtbot, hub):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window._header.assistant.click()
    engine = window._engine
    try:
        await engine._setup_tools(WRITE)
        engine._set_state(EngineState.ACTIVE)
        await engine._handle_tool_call(NAME, {"category": "light"})
        card = window.assistant_mode.home.carousel.cards["card:home"]
        card.rows[0].click()
        slider = card.lighting.brightness
        assert slider.isVisible() and slider.value() == 80
        middle = QPoint(round(sum(slider._ends()) / 2), slider.height() // 2)
        qtbot.mouseClick(slider, Qt.LeftButton, pos=middle)
        tap = card.pending
        assert tap and not slider.isEnabled()
        qtbot.mouseClick(slider, Qt.LeftButton, pos=middle)
        await asyncio.sleep(0.05)
        assert card.pending is None and card.notice == "Confirmed"
        assert len(hub.calls) == 4 and hub.level == 50
        assert (
            card.expanded == 0 and len(card.data.items) == 2 and "50%" in card.data.items[0].detail
        )
        card.rows[0].click()
        card.rows[1].click()
        assert card.heading() != "Confirmed"
        card.rows[0].click()
        card.rows[0].click()
        engine.control_home(tap)
        await asyncio.sleep(0.02)
        assert len(hub.calls) == 4
        hub.fail = True
        card.buttons[0].click()
        await asyncio.sleep(0.05)
        assert card.notice == "Not confirmed" and card.buttons[0].isEnabled()
        assert len(hub.calls) == 6 and card.data.items[0].value == "on"
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


async def test_switch_has_no_brightness_buttons_and_read_only_has_no_controls(qtbot, hub):
    from PySide6.QtWidgets import QWidget

    from roomkit_assistant.cards.home.view import HomeButton
    from roomkit_assistant.home_tools import HomeService

    parent = QWidget()
    qtbot.addWidget(parent)
    view = HomeButton(parent)
    parent.show()
    for settings, count in [(READ, 0), (WRITE, 2)]:
        service = HomeService.create(settings, lambda: True)
        _, reading = await service.call(NAME, {"category": "switch"})
        view.display(reading)
        view.present(True)
        view.rows[0].click()
        assert sum(button.isVisible() for button in view.buttons) == count
    assert all(name == LIVE_CONTEXT for name, _ in hub.calls)


def test_opt_in_and_revocation_survive_settings_close_without_enabling_mcp(qtbot):
    from roomkit_assistant.settings import load_settings, save_settings
    from roomkit_assistant.widgets.settings.panel import SettingsPanel

    save_settings(READ)
    for enabled in (True, False):
        panel = SettingsPanel()
        qtbot.addWidget(panel)
        group = panel.page("tools_skills")
        group.tabs.bar.setCurrentIndex(1)
        home = group.tools.home
        assert home.control.isChecked() is not enabled
        home.control.click()
        group.tabs.bar.setCurrentIndex(0)
        group.tabs.bar.setCurrentIndex(1)
        assert home.control.isChecked() is enabled
        panel.reject()
        saved = load_settings()
        assert saved[GRANT] == (grant(HUB) if enabled else "")
        assert not json.loads(saved["mcp_servers"])[0]["enabled"]
        assert saved[SERVER] == HUB["id"]


@pytest.mark.parametrize("level", [0, 92, 100, None, ""])
async def test_power_ignores_unused_brightness_without_changing_scope(hub, level):
    from roomkit_assistant.home_tools import HomeService

    service = HomeService.create(WRITE, lambda: True)
    command = dict(
        action="off", device="Desk lamp", room="", all_lights=False, category="", level=level
    )
    original = command.copy()
    result, card = await service.call(CONTROL, command)
    assert json.loads(result)["confirmed"] and card.items[0].value == "off"
    assert command == original
    assert hub.calls[1] == ("hubitat_turn_off", {"deviceId": 24567})
    assert hub.calls[0][1]["query"] == "Desk lamp" and "room" not in hub.calls[0][1]
    assert len(hub.calls) == 3


async def test_zero_brightness_remains_an_explicit_dimming_command(hub):
    from roomkit_assistant.home_tools import HomeService

    service = HomeService.create(WRITE, lambda: True)
    text, card = await service.call(CONTROL, dict(action="set_level", device="Desk lamp", level=0))
    assert json.loads(text)["confirmed"] and card.items[0].value == "off"
    assert hub.calls[1] == ("hubitat_light_set", {"deviceId": 24567, "level": 0, "on": False})
    assert len(hub.calls) == 3


@pytest.mark.parametrize(
    "extra",
    [
        {"device": "", "room": "Office"},
        {"device": "Desk lamp", "room": "Office", "all_lights": True},
        {"device": "Desk lamp", "category": "thermostat"},
        {"device": "Desk lamp", "deviceId": 24567},
        {"device": "Desk lamp", "level": 101},
        {"device": "Desk lamp", "level": False},
    ],
)
async def test_voice_placeholders_cannot_broaden_scope_or_skip_validation(hub, extra, caplog):
    from roomkit_assistant.home_tools import HomeService

    service = HomeService.create(WRITE, lambda: True)
    with caplog.at_level("INFO", logger="roomkit_assistant.home_tools"):
        result, card = await service.call(CONTROL, {"action": "off", "level": 0, **extra})
    assert not hub.calls and card is None
    assert "No command sent" in result
    assert "Home control refused" in caplog.text
    assert "Office" not in caplog.text and "Desk lamp" not in caplog.text
