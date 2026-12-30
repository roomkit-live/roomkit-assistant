"""A missing release adapter must fail CI even when integration tests skip it."""

import platform
import sys
from importlib import import_module

import pytest


@pytest.mark.parametrize(
    ("module", "required"),
    [
        ("roomkit.voice.stt", "STTMode StreamingSTTAdapter"),
        ("roomkit.voice.tts", "TTSMode"),
        ("roomkit.voice.pipeline", "PlaybackDenoiserProvider DenoisedVADProvider"),
        ("roomkit.tools", "MCPAnswer MCPToolProvider"),
        (
            "roomkit_tools",
            "NetworkEventSource ScheduleEventSource Schedule ChecklistTool HomeControlTool "
            "WatchTool AutomationTool UiSession AppleMail AppleMailTool "
            "MicrosoftGraph MicrosoftGraphTool",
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
    missing = [name for name in required.split() if not hasattr(exports, name)]
    assert not missing, f"{module} is missing required release adapters: {', '.join(missing)}"


def test_native_provider_capabilities():
    """Exercise Assistant's capability checks without linking a device or loading a model."""
    mac = sys.platform == "darwin" and platform.machine() == "arm64"
    mac_version = int(platform.mac_ver()[0].split(".")[0]) if mac else 0
    linux = sys.platform == "linux" and platform.machine() == "x86_64"
    if sys.implementation.name != "cpython" or not (linux or mac_version >= 26):
        pytest.skip("Native providers are optional on this platform")

    from roomkit_providers.whatsapp.personal import WhatsAppDevice

    from roomkit_assistant import (
        features,
        whatsapp_calls,
        whatsapp_chat,
        whatsapp_permissions,
        whatsapp_voice,
    )

    source = whatsapp_chat.source_type()
    assert source is not None
    assert callable(WhatsAppDevice.list_groups)
    assert callable(source.reply_text)
    assert callable(source.mark_read)
    assert set(whatsapp_permissions.dedicated_options(source)) == {
        "delivery_receipts",
        "offline_grace",
    }
    assert whatsapp_chat.supports_own_groups(source)
    assert whatsapp_chat.supports_group_media(source)
    assert whatsapp_chat.supports_private_media(source)
    assert whatsapp_voice.supported(source)
    assert whatsapp_calls.backend() is not None
    assert features.native_phonon()
    assert not features.missing_modules("wakeword-tinyasr")

    if mac:
        # The bridge ships with Assistant. The runtime is an optional download.
        from roomkit_providers.stt.mlx_audio import MLXAudioSTTProvider

        assert callable(MLXAudioSTTProvider)
    if mac_version >= 27:
        assert not features.missing_modules("uzu")
