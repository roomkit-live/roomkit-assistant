"""Offline settings, provider and audio contracts for roomkit-providers 0.1.0."""

import asyncio

import pytest
from roomkit import RealtimeVoiceChannel, RoomKit
from roomkit.voice.realtime import MockRealtimeProvider, MockRealtimeTransport

from roomkit_assistant import (
    desktop_profiles,
    features,
    phone_profiles,
    realtime_providers,
    whatsapp_agents,
)
from roomkit_assistant.agent_profiles import AgentLibrary, AgentProfile
from roomkit_assistant.engine_realtime import _injects_images
from roomkit_assistant.missing_key import MissingKeyError
from roomkit_assistant.native_realtime import (
    FISH_MODEL,
    GEMINI_DUPLEX_1,
    GEMINI_LIVE_1,
    NATIVE_GEMINI,
    channel_rates,
)
from roomkit_assistant.realtime_providers import build_provider_config, build_realtime_provider
from roomkit_assistant.settings import _DEFAULTS, _SECRET_KEYS
from roomkit_assistant.whatsapp_access import PrivateChat
from roomkit_assistant.widgets.settings.agent_profiles import AgentProfilesPage
from roomkit_assistant.widgets.settings.realtime_section import RealtimeSection

VOICE = "0123456789abcdef" * 2


@pytest.mark.parametrize("model", NATIVE_GEMINI)
def test_two_gemini_menus_and_supported_options(qtbot, model):
    settings = {
        **_DEFAULTS,
        "gemini_proactive_audio": True,
        "gemini_language": "fr-FR",
        "gemini_thinking_level": "medium",
        "gemini_custom_vocabulary": "Matcha",
    }
    page = RealtimeSection(settings)
    qtbot.addWidget(page)
    combo = page.gemini_model
    assert combo.currentText() == _DEFAULTS["model"]
    assert [combo.itemText(i) for i in range(combo.count())].count(model) == 1
    combo.setCurrentText(model)
    stored = page.get_settings()
    assert stored["model"] == model
    assert build_provider_config("gemini", stored) == {"thinking_level": "MEDIUM"}
    assert page.gemini_language.isHidden()
    generation = page._gemini_generation
    assert not generation.thinking_level.isHidden()
    assert generation.custom_vocabulary.isHidden()
    combo.setCurrentText(_DEFAULTS["model"])
    assert not page.gemini_language.isHidden()
    assert page.gemini_language.currentData() == "fr-FR"
    assert page.gemini_proactive_audio.isChecked()
    assert page._native_note.isHidden()
    assert generation.thinking_level.isHidden()


def test_native_gemini_selection_without_google_sdk(qtbot, monkeypatch):
    monkeypatch.setattr(
        features, "missing_modules", lambda key: ("google.genai",) if key == "gemini" else ()
    )
    page = RealtimeSection(_DEFAULTS)
    qtbot.addWidget(page)
    assert "not installed" in page.provider.currentText()
    page.gemini_model.setCurrentText(GEMINI_LIVE_1)
    assert page.provider.currentText() == "Google Gemini"
    assert page._install.isHidden()
    page.gemini_model.setCurrentText(_DEFAULTS["model"])
    assert "not installed" in page.provider.currentText()
    assert not page._install.isHidden()


def test_fish_settings_and_key(qtbot):
    assert "fish_audio_api_key" in _SECRET_KEYS
    settings = {
        **_DEFAULTS,
        "provider": "fish_audio",
        "fish_audio_voice": VOICE,
        "fish_audio_language": "fr-CA",
    }
    page = RealtimeSection(settings)
    qtbot.addWidget(page)
    assert page.gemini_voice.isHidden() and not page.fish_voice.isHidden()
    stored = page.get_settings()
    assert stored["provider"] == "fish_audio"
    assert stored["fish_audio_voice"] == VOICE
    assert stored["fish_audio_language"] == "fr-CA"
    assert stored["fish_audio_model"] == FISH_MODEL
    page.provider.setCurrentIndex(0)
    assert page.fish_voice.isHidden()
    assert page.get_settings()["fish_audio_voice"] == VOICE


def test_profile_preserves_last_valid_voice_and_switches_models(qtbot):
    profile = AgentProfile(id="b" * 32, name="Matcha")
    library = AgentLibrary(profiles=(*AgentLibrary().profiles, profile))
    page = AgentProfilesPage({**_DEFAULTS, "agent_profiles": library.model_dump_json()})
    qtbot.addWidget(page)
    page.catalog.rows[1].manage.click()
    editor = page.editor
    editor.provider.setCurrentIndex(editor.provider.findData("fish_audio"))
    assert page.profiles[profile.id].model == FISH_MODEL
    assert page.profiles[profile.id].voice == ""
    editor.voice.setEditText(VOICE)
    editor.voice.setEditText("partial")
    assert editor.name_warning.text()
    saved = AgentLibrary.read(page.get_settings()["agent_profiles"]).by_id()[profile.id]
    assert saved.voice == VOICE
    editor.voice.clearEditText()
    assert page.profiles[profile.id].voice == ""
    editor.provider.setCurrentIndex(editor.provider.findData("gemini"))
    assert not editor.voice.isEditable()
    for model in NATIVE_GEMINI:
        editor.model.setCurrentText(model)
        assert page.profiles[profile.id].model == model
        assert page.profiles[profile.id].voice == "Aoede"


@pytest.mark.parametrize("voice", ["", VOICE])
def test_voice_override_for_live_and_both_call_directions(voice):
    profile = AgentProfile(
        id="d" * 32, name="Guest", provider="fish_audio", model=FISH_MODEL, voice=voice
    )
    library = AgentLibrary(profiles=(*AgentLibrary().profiles, profile))
    settings = {
        **_DEFAULTS,
        "agent_profiles": library.model_dump_json(),
        "phone_profile_id": profile.id,
        "fish_audio_voice": "a" * 32,
    }
    chat = PrivateChat(agent_id=profile.id)
    incoming, _ = whatsapp_agents.private(settings, chat, call=True)
    outbound = phone_profiles.selected_profile(settings).apply(settings)
    live = desktop_profiles.session_settings(settings, profile, typed=False)
    for effective in (live, incoming, outbound):
        assert effective["provider"] == "fish_audio"
        assert effective["fish_audio_voice"] == voice
        assert effective["fish_audio_model"] == FISH_MODEL
    text, _ = whatsapp_agents.private(settings, chat)
    assert settings["provider"] == text["provider"] == "gemini"
    assert text["fish_audio_voice"] == "a" * 32


@pytest.mark.parametrize("model", [GEMINI_LIVE_1, GEMINI_DUPLEX_1, FISH_MODEL])
async def test_installed_bridge(model):
    if not features.is_available("native-realtime"):
        pytest.skip("Requires the native CPython wheel")
    settings = {
        "api_key": "test-google",
        "fish_audio_api_key": "test-fish",
        "fish_audio_language": "fr-CA",
        "model": model,
    }
    name = "fish_audio" if model == FISH_MODEL else "gemini"
    provider, voice, selected = build_realtime_provider(name, settings)
    try:
        assert type(provider).__module__.startswith("roomkit_providers.realtime.")
        assert selected == provider.model_name == model
        assert provider.full_duplex is (model == GEMINI_DUPLEX_1)
        assert _injects_images(provider) is (model == GEMINI_LIVE_1)
        assert voice == ("" if name == "fish_audio" else "Aoede")
    finally:
        await provider.close()


def test_required_component_and_credentials_before_connect(monkeypatch):
    required = []
    monkeypatch.setattr(realtime_providers, "require", required.append)
    with pytest.raises(MissingKeyError, match="Fish Audio"):
        build_realtime_provider("fish_audio", {"api_key": "google-only"})
    with pytest.raises(ValueError, match="voice ID"):
        build_realtime_provider(
            "fish_audio", {"fish_audio_api_key": "test", "fish_audio_voice": "bad"}
        )
    for model in NATIVE_GEMINI:
        with pytest.raises(MissingKeyError, match="Google"):
            build_realtime_provider("gemini", {"model": model})
    with pytest.raises(MissingKeyError):
        build_realtime_provider("gemini", {})
    assert required == ["native-realtime"] * 4 + ["gemini"]


async def test_desktop_pcm_reaches_duplex_at_16khz():
    provider = MockRealtimeProvider(model=GEMINI_DUPLEX_1, full_duplex=True)
    transport = MockRealtimeTransport()
    async with RoomKit() as kit:
        channel = RealtimeVoiceChannel(
            "voice", provider=provider, transport=transport, **channel_rates(provider, 24000)
        )
        kit.register_channel(channel)
        room = await kit.create_room()
        await kit.attach_channel(room.id, "voice")
        session = await channel.start_session(room.id, "local", None)
        request = next(call.args for call in provider.calls if call.method == "connect")
        assert request["input_sample_rate"] == 16000
        assert request["output_sample_rate"] == 24000
        for _ in range(5):
            await transport.simulate_client_audio(session, b"\x00\x18" * 480)
        async with asyncio.timeout(3):
            while len(provider.sent_audio) < 5:
                await asyncio.sleep(0.01)
        samples = sum(len(pcm) // 2 for _, pcm in provider.sent_audio)
        assert 1400 <= samples <= 1600  # 100 ms with room for resampler delay
        await channel.end_session(session)
