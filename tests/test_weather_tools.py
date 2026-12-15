"""Weather is a host-configured session tool that drives one card directly."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.weather_tools import WeatherTools, weather_backend


def reading(location="Montréal, CA", target="2026-12-31"):
    return {
        "provider": "openweathermap",
        "location": location,
        "observed_at": "2026-12-31T22:15",
        "target_date": target,
        "condition": "clear",
        "temperature_c": -4,
        "apparent_temperature_c": -9,
        "is_day": False,
        "hourly": [],
        "daily": [
            {
                "day": "2027-01-01",
                "condition": "snow",
                "temperature_min_c": -8,
                "temperature_max_c": -2,
            }
        ],
    }


def test_backend_is_an_explicit_host_choice():
    native = pytest.importorskip("roomkit_tools.weather")
    assert isinstance(weather_backend({"openweathermap_api_key": "unused"}), native.OpenMeteo)
    settings = {"weather_provider": "openweathermap"}
    with pytest.raises(ValueError, match="API key"):
        weather_backend(settings)
    with pytest.raises(ValueError, match="provider"):
        weather_backend({"weather_provider": "other"})
    backend = weather_backend({**settings, "openweathermap_api_key": "test-key"})
    assert isinstance(backend, native.OpenWeatherMap)


async def test_session_weather_without_web_updates_one_card_in_the_same_language(
    qapp, monkeypatch
):
    native = pytest.importorskip("roomkit_tools.weather")
    calls = AsyncMock(
        side_effect=[
            {"text": "today", "data": reading()},
            {"text": "tomorrow", "data": reading(target="2027-01-01")},
        ]
    )
    monkeypatch.setattr(native.WeatherTool, "call", calls)
    engine = Engine()
    cards = []
    engine.card_requested.connect(cards.append)
    settings = {
        "conversation_memory": False,
        "disabled_tools": '["web_search","web_fetch"]',
        "weather_provider": "openweathermap",
        "openweathermap_api_key": "host-secret",
        "weather_location": "Paris",
    }
    try:
        tools = await engine._setup_tools(settings)
        engine._set_state(EngineState.ACTIVE)
        definitions = {tool["name"]: tool for tool in tools.builtin}
        assert "web_search" not in definitions
        weather = definitions["get_weather"]
        assert "host-secret" not in str(weather) and "Paris" not in str(weather)
        assert "automatically" in weather["description"]
        assert weather["parameters"]["properties"]["day_offset"]["type"] == "integer"

        args = {"location": "Montréal", "language": "fr"}
        assert await engine._handle_tool_call("get_weather", args) == "today"
        assert await engine._handle_tool_call("get_weather", {"day_offset": 1}) == "tomorrow"
        assert calls.await_args.args == ({**args, "day_offset": 1},)
        today, tomorrow = cards
        assert today.id == tomorrow.id == "weather"
        assert today.source == "OpenWeatherMap" and today.icon == "moon"
        assert today.apparent() == "Ressenti -9°"
        assert tomorrow.period == "Ven 1 · Max"
        assert tomorrow.condition == "Neige" and tomorrow.temperature == -2
        assert tomorrow.feels_like is None
    finally:
        await engine._cleanup()
        engine._set_state(EngineState.IDLE)


async def test_weather_and_display_can_be_disabled_independently(qapp, monkeypatch):
    native = pytest.importorskip("roomkit_tools.weather")
    calls = AsyncMock(return_value={"text": "today", "data": reading()})
    monkeypatch.setattr(native.WeatherTool, "call", calls)
    engine = Engine()
    cards = []
    engine.card_requested.connect(cards.append)
    try:
        tools = await engine._setup_tools({"disabled_tools": '["show_card"]'})
        engine._set_state(EngineState.ACTIVE)
        definition = next(t for t in tools.builtin if t["name"] == "get_weather")
        assert "automatically" not in definition["description"]
        assert await engine._handle_tool_call("get_weather", {"location": "Montréal"}) == "today"
        assert not cards
        engine._call_apps = ["phone"]
        assert "unavailable" in await engine._handle_engine_tool("get_weather", {})
        calls.assert_awaited_once()
    finally:
        await engine._cleanup()
        engine._set_state(EngineState.IDLE)


@pytest.mark.parametrize(
    "settings", [{"disabled_tools": '["get_weather"]'}, {"weather_provider": "openweathermap"}]
)
async def test_unavailable_weather_is_omitted(qapp, settings):
    engine = Engine()
    notices = []
    engine.session_notice.connect(notices.append)
    try:
        tools = await engine._setup_tools(settings)
        assert "get_weather" not in {tool["name"] for tool in tools.builtin}
        if "weather_provider" in settings:
            pytest.importorskip("roomkit_tools.weather")
            assert any("API key" in notice for notice in notices)
    finally:
        await engine._cleanup()


async def test_a_slow_lookup_cannot_replace_a_newer_city():
    from roomkit.tools.context import current_tool_call

    slow = asyncio.Event()
    started = asyncio.Event()
    cards = []

    class Adapter:
        async def handler(self, name, arguments):
            city = arguments["location"]
            if city == "Paris":
                started.set()
                await slow.wait()
            current_tool_call().structured_content = {"data": reading(city)}
            return city

    service = WeatherTools(Adapter(), cards.append)
    first = asyncio.create_task(service.call("get_weather", {"location": "Paris"}))
    await started.wait()
    assert await service.call("get_weather", {"location": "Lyon"}) == "Lyon"
    slow.set()
    assert await first == "Paris"
    assert [card.location for card in cards] == ["Lyon"]


async def test_tomorrow_after_utc_midnight_matches_the_city_and_the_card(monkeypatch):
    native = pytest.importorskip("roomkit_tools.weather")
    data = reading("Québec, CA", target="2026-12-15")
    data["observed_at"] = "2026-12-14T22:45"
    data["daily"] = [
        {
            "day": "2026-12-15",
            "condition": "rain",
            "temperature_min_c": 5.6,
            "temperature_max_c": 13.3,
        },
        {
            "day": "2026-12-16",
            "condition": "snow",
            "temperature_min_c": -1.8,
            "temperature_max_c": 5.6,
        },
    ]
    hourly = "hourly_time_c_condition_precipitation_percent"
    summary = {**data, hourly: [["11:00", 13.3, "cloudy", 16]]}
    summary.pop("hourly")
    lookup = AsyncMock(return_value={"data": data, "text": json.dumps(summary)})
    monkeypatch.setattr(native.WeatherTool, "call", lookup)
    cards = []
    service = WeatherTools.create({}, cards.append)
    args = {"day_offset": 1, "location": "Québec", "language": "fr"}
    result = json.loads(await service.call("get_weather", args))
    (card,) = cards
    assert result["target_date"] == "2026-12-15" and card.period == "Mar 15 · Max"
    assert result["forecast"]["condition"] == "rain" and card.icon == "rain"
    assert result["forecast"]["temperature_max_c"] == card.temperature == 13.3
    assert result[hourly] == summary[hourly]
    assert "2026-12-16" not in json.dumps(result)
    assert len(card.daily) == 2
    assert json.loads(await service.call("get_weather", {"location": "Québec"})) == summary
