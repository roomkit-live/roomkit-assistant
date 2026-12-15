"""Lighting intents and touch gestures use the authorized assistant connection."""

import asyncio
import json

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QWidget
from vc_harness import until

from roomkit_assistant import home_sources
from roomkit_assistant.cards.home.controls import LightControls
from roomkit_assistant.cards.home.reading import HomeTarget, home_card
from roomkit_assistant.cards.home.view import HomeButton
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.home_control import CONTROL, GRANT, grant
from roomkit_assistant.home_sources import LIVE_CONTEXT, PROVIDER, SERVER
from roomkit_assistant.home_tools import NAME, HomeService
from roomkit_assistant.widgets.main_window import MainWindow

pytest.importorskip("roomkit_tools.home_control")
HUB = dict(
    name="Hubitat",
    id="lighting",
    url="https://hub.invalid",
    transport="streamable_http",
    enabled=False,
)
SETTINGS = {
    PROVIDER: "hubitat",
    SERVER: HUB["id"],
    GRANT: grant(HUB),
    "mcp_servers": json.dumps([HUB]),
}


@pytest.fixture
def bulb(monkeypatch):
    class Hub:
        writes = []
        attributes = dict(
            switch="on", level=68, colorMode="RGB", hue=0, saturation=100, colorTemperature=2700
        )

        def __init__(self, configs, *, standby):
            assert standby and len(configs) == 1

        async def connect_all(self):
            pass

        async def close_all(self):
            pass

        def get_tool_server(self, name):
            assert name in {LIVE_CONTEXT, "hubitat_light_set"}
            return "Hubitat"

        async def handle_tool_call(self, name, args):
            if name == "hubitat_light_set":
                self.writes.append(args.copy())
                self.attributes.update({k: v for k, v in args.items() if k in self.attributes})
                if "hue" in args:
                    self.attributes["colorMode"] = "RGB"
                if "colorTemperature" in args:
                    self.attributes["colorMode"] = "CT"
                return json.dumps({"result": "ok"})
            assert name == LIVE_CONTEXT
            row = dict(
                id=77,
                displayName="Desk lamp",
                capabilities=["Light", "SwitchLevel", "ColorControl", "ColorTemperature"],
                attributes=[
                    dict(name=k, value=str(v), unit="K" if k == "colorTemperature" else "")
                    for k, v in self.attributes.items()
                ],
            )
            return json.dumps({"result": json.dumps({"devices": [row]})})

    monkeypatch.setattr(home_sources, "MCPManager", Hub)
    return Hub


@pytest.mark.parametrize(
    "options,shown",
    [
        ({}, (False, False, False)),
        ({"dimmable": True}, (True, False, False)),
        ({"color": True}, (False, True, False)),
        ({"tunable_white": True}, (False, False, True)),
        (
            {"dimmable": True, "color": True, "tunable_white": True, "mode": "white"},
            (True, False, True),
        ),
    ],
)
def test_controls_follow_capabilities_not_display_text(qtbot, options, shown):
    root = QWidget()
    qtbot.addWidget(root)
    view = HomeButton(root)
    view.resize(406, 204)
    root.show()
    device = dict(
        label="Lamp", state="on", detail="level 50% · colorTemperature", lighting=options
    )
    for allowed in (True, False):
        view.display(
            home_card(
                dict(devices=[device], provider="hubitat", truncated=False),
                {"category": "light"},
                controls=allowed,
            )
        )
        view.present(True)
        view.rows[0].click()
        controls = view.lighting
        assert (
            controls.brightness.isVisible(),
            controls.swatches[0].isVisible(),
            controls.temperature.isVisible(),
        ) == (shown if allowed else (False, False, False))
        assert controls.white_tab.isVisible() == bool(
            allowed and options.get("color") and options.get("tunable_white")
        )
        assert not view.grab().isNull()


def test_missing_mode_keeps_white_tab_only_for_the_same_lamp(qtbot):
    root = QWidget()
    qtbot.addWidget(root)
    controls = LightControls(root)
    lamp = HomeTarget(
        label="Desk lamp", room="Office", category="light", color=True, tunable_white=True
    )
    controls.bind(lamp, busy=False)
    controls.white_tab.click()
    controls.bind(lamp.model_copy(), busy=False)
    assert controls.white_tab.isChecked() and controls.temperature.reported is None
    controls.bind(lamp.model_copy(update={"room": "Study"}), busy=False)
    assert controls.color_tab.isChecked()


async def test_model_color_white_and_power_ignore_only_unused_placeholders(bulb):
    service = HomeService.create(SETTINGS, lambda: True)
    schema = service.definition(name=CONTROL, cards=True)["parameters"]["properties"]
    assert {"set_color", "set_white"}.issubset(schema["action"]["enum"])
    assert schema["kelvin"]["maximum"] == 6500
    filled = dict(
        device="Desk lamp",
        category="light",
        room="",
        all_lights=False,
        hue=0,
        level=0,
        saturation=100,
        kelvin=2700,
    )
    text, card = await service.call(CONTROL, {**filled, "action": "set_color", "hue": 240})
    assert card.confirmed and card.targets[0].mode == "color"
    assert "deviceId" not in text
    assert bulb.writes == [dict(deviceId=77, on=True, hue=67, saturation=100)]
    _, card = await service.call(CONTROL, {**filled, "action": "set_white", "level": 42})
    assert card.confirmed and card.targets[0].mode == "white"
    assert bulb.writes[-1] == dict(deviceId=77, on=True, colorTemperature=2700, level=42)
    text, card = await service.call(CONTROL, {**filled, "action": "set_white", "kelvin": 9000})
    assert card is None and "error" in text and len(bulb.writes) == 2
    text, card = await service.call(CONTROL, {**filled, "action": "set_color", "level": False})
    assert card is None and "error" in text and len(bulb.writes) == 2


async def test_color_picker_and_temperature_drag_do_not_move_the_carousel(qtbot, bulb):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window._header.assistant.click()
    engine = window._engine
    try:
        await engine._setup_tools(SETTINGS)
        engine._set_state(EngineState.ACTIVE)
        await engine._handle_tool_call(NAME, {"category": "light"})
        deck = window.assistant_mode.home.carousel
        view = deck.cards["card:home"]
        view.rows[0].click()
        controls = view.lighting
        blue = next(b for b in controls.swatches if b.accessibleName() == "Blue")
        qtbot.mouseClick(blue, Qt.LeftButton)
        await until(lambda: view.pending is None)
        assert bulb.writes == [dict(deviceId=77, on=True, hue=67, saturation=100)]
        controls.white_tab.click()
        slider = controls.temperature
        assert slider.isVisible() and len(bulb.writes) == 1
        left, right = slider._ends()
        start = QPoint(round(left), slider.height() // 2)
        end = QPoint(round(right), slider.height() // 2)
        qtbot.mousePress(slider, Qt.LeftButton, pos=start)
        qtbot.mouseMove(slider, end)
        await asyncio.sleep(0)
        assert len(bulb.writes) == 1
        qtbot.mouseRelease(slider, Qt.LeftButton, pos=end)
        await until(lambda: view.pending is None)
        assert bulb.writes[-1] == dict(deviceId=77, on=True, colorTemperature=6500)
        assert len(bulb.writes) == 2 and view.data.confirmed
        assert view.current and view.expanded == 0 and slider.isVisible()
        assert slider.value() == 6500
        slider.setFocus()
        qtbot.keyClick(slider, Qt.Key_Left)
        await until(lambda: view.pending is None)
        assert len(bulb.writes) == 3 and bulb.writes[-1]["colorTemperature"] == 6400
        assert view.current
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()
