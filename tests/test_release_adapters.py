"""A missing core adapter must fail CI even when integration tests skip it."""

from importlib import import_module

import pytest


@pytest.mark.parametrize(
    ("module", "required"),
    [
        ("roomkit.voice.stt", "STTMode StreamingSTTAdapter"),
        ("roomkit.voice.tts", "TTSMode"),
        (
            "roomkit_tools",
            "NetworkEventSource ScheduleEventSource Schedule ChecklistTool HomeControlTool "
            "WatchTool AutomationTool",
        ),
        ("roomkit_tools.agenda", "AppleCalendar AppleReminders"),
        ("roomkit_tools.clock", "SystemClock"),
        ("roomkit_tools.home_control", "HubitatControlBackend"),
        ("roomkit_tools.maps", "GraphHopper Osrm"),
        ("roomkit_tools.recipe", "RecipeTool MemoryRecipeBackend"),
        ("roomkit_tools.weather", "OpenMeteo OpenWeatherMap"),
        ("roomkit_tools.watches", "WebWatch WeatherWatch TwelveDataWatch"),
        (
            "roomkit_tools.roomkit",
            "GetWeather GetRoute ManageChecklist ManageRecipe ManageWatches ManageAutomations",
        ),
        ("roomkit_tools.roomkit_telephony", "RoomKitTelephonyBackend"),
    ],
)
def test_release_adapters(module, required):
    exports = import_module(module)
    assert not [name for name in required.split() if not hasattr(exports, name)]
