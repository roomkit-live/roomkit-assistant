"""Direct routes have host-selected providers and a private, replaceable card."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from roomkit_assistant.cards.route.estimate import route_card
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.route_tools import RouteTools, route_backend
from roomkit_assistant.toolset import SESSION_TOOLS
from roomkit_assistant.widgets.main_window import MainWindow


def estimate(mode="driving", provider="osrm", seconds=3810, meters=33100):
    return {
        "provider": provider,
        "origin": "Old Station",
        "destination": "Harbour",
        "mode": mode,
        "duration_seconds": seconds,
        "distance_meters": meters,
        "attribution": "© OpenStreetMap contributors",
    }


def result(**kwargs):
    data = estimate(**kwargs)
    return {"text": json.dumps(data), "data": data}


def test_only_the_host_selects_a_provider():
    maps = pytest.importorskip("roomkit_tools.maps")
    assert isinstance(route_backend({"graphhopper_api_key": "unused"}), maps.Osrm)
    config = {"route_provider": "graphhopper"}
    with pytest.raises(ValueError, match="API key"):
        route_backend(config)
    with pytest.raises(ValueError, match="Choose"):
        route_backend({"route_provider": "unknown"})
    assert isinstance(
        route_backend({**config, "graphhopper_api_key": "test-key"}), maps.GraphHopper
    )


def test_route_units_and_invalid_metrics():
    card = route_card(estimate())
    assert card.value == "1 h 4 min" and card.detail == "Driving · 33.1 km"
    assert card.source == "OSRM"
    short = route_card(estimate("walking", "graphhopper", seconds=25, meters=35))
    assert short.value == "1 min" and short.detail == "Walking · 35 m"
    assert short.source == "GraphHopper"
    for seconds in (float("nan"), float("inf"), True, -1, 0):
        with pytest.raises(ValueError):
            route_card(estimate(seconds=seconds))


async def test_session_routes_update_one_card_without_saving_places_in_activity(
    qtbot, monkeypatch
):
    maps = pytest.importorskip("roomkit_tools.maps")
    calls = AsyncMock(side_effect=[result(), result(mode="cycling")])
    monkeypatch.setattr(maps.RouteTool, "call", calls)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window._header.assistant.click()
    engine = window._engine
    logged = []
    engine.tool_started.connect(lambda call: logged.append(call.arguments_json))
    engine.tool_finished.connect(lambda value: logged.append(value.text))
    try:
        tools = await engine._setup_tools({"disabled_tools": '["web_search","web_fetch"]'})
        definition = next(t for t in tools.builtin if t["name"] == "get_route")
        assert "automatically" in definition["description"]
        assert "get_route" in SESSION_TOOLS
        assert definition["parameters"]["properties"]["mode"]["type"] == "string"
        engine._set_state(EngineState.ACTIVE)
        args = {"origin": "Old Station", "destination": "Harbour"}
        output = await engine._handle_tool_call("get_route", args)
        assert json.loads(output)["origin"] == "Old Station"
        deck = window.assistant_mode.home.carousel
        card = deck.cards["card:route"]
        assert card.credit.isVisible() and card.feedback.isVisible()
        assert not card.grab().isNull()
        await engine._handle_tool_call("get_route", {"mode": "cycling"})
        assert calls.await_args.args == ({**args, "mode": "cycling"},)
        assert list(deck.cards) == ["card:route"] and deck.cards["card:route"] is card
        assert "Cycling" in card.accessibleName()
        assert "Old Station" not in str(logged) and "Harbour" not in str(logged)
        assert "error" in await engine._handle_tool_call("get_route", {"destination": "Elsewhere"})
        assert calls.await_count == 2
        engine._set_state(EngineState.IDLE)
        assert "card:route" not in deck.cards
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


async def test_cards_off_and_cross_room_calls(qapp, monkeypatch):
    from roomkit.tools.context import tool_turn_context

    maps = pytest.importorskip("roomkit_tools.maps")
    calls = AsyncMock(return_value=result(provider="graphhopper"))
    monkeypatch.setattr(maps.RouteTool, "call", calls)
    engine = Engine()
    cards = []
    engine.card_requested.connect(cards.append)
    try:
        tools = await engine._setup_tools(
            {
                "route_provider": "graphhopper",
                "graphhopper_api_key": "secret-key",
                "disabled_tools": '["show_card"]',
            }
        )
        definition = next(t for t in tools.builtin if t["name"] == "get_route")
        assert "secret-key" not in str(definition)
        assert "automatically" not in definition["description"]
        engine._set_state(EngineState.ACTIVE)
        args = {"origin": "A", "destination": "B"}
        with tool_turn_context(room_id="other"):
            assert "unavailable" in await engine._handle_tool_call("get_route", args)
        assert "graphhopper" in await engine._handle_tool_call("get_route", args)
        assert not cards and calls.await_count == 1
    finally:
        await engine._cleanup()


@pytest.mark.parametrize("case", ["disabled", "missing-key", "call"])
async def test_no_provider_fallback_or_calls(qapp, case):
    pytest.importorskip("roomkit_tools.maps")
    engine = Engine()
    settings = {}
    if case == "disabled":
        settings["disabled_tools"] = '["get_route"]'
    elif case == "missing-key":
        settings["route_provider"] = "graphhopper"
    else:
        engine._call_apps = [("app", "call")]
    notices = []
    engine.session_notice.connect(notices.append)
    try:
        tools = await engine._setup_tools(settings)
        assert "get_route" not in {tool["name"] for tool in tools.builtin}
        if case == "missing-key":
            assert any("GraphHopper" in message for message in notices)
    finally:
        engine._call_apps = []
        await engine._cleanup()


async def test_slow_response_cannot_replace_newer_route():
    pending = asyncio.Event()
    started = asyncio.Event()
    cards = []

    class Adapter:
        async def handler(self, name, args):
            if args["mode"] == "walking":
                started.set()
                await pending.wait()
            return result(mode=args["mode"])["text"]

    service = RouteTools(Adapter(), cards.append)
    args = {"origin": "A", "destination": "B"}
    first = asyncio.create_task(service.call("get_route", {**args, "mode": "walking"}))
    await started.wait()
    await service.call("get_route", {**args, "mode": "cycling"})
    pending.set()
    await first
    assert len(cards) == 1 and "Cycling" in cards[0].detail
