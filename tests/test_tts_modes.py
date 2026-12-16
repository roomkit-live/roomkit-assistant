"""The preference belongs to the channel, so a cached engine can be reused."""

import pytest

from roomkit_assistant import tts
from roomkit_assistant.engine_vc import _build_voice_channel


def test_synthesis_preference_supports_older_roomkit(monkeypatch):
    engine = object()
    settings = {"vc_tts_streaming": False}
    monkeypatch.setattr(tts, "supports_tts_modes", lambda: False)
    assert tts.synthesis_options(settings, engine) == {}
    monkeypatch.setattr(tts, "supports_tts_modes", lambda: True)
    assert tts.synthesis_options({}, engine) == {}
    assert tts.synthesis_options(settings, None) == {}
    assert tts.synthesis_options(settings, engine) == {"tts_mode": "batch"}
    settings["vc_tts_provider"] = "elevenlabs"
    assert tts.synthesis_options(settings, engine) == {}


@pytest.mark.skipif(not tts.supports_tts_modes(), reason="requires RoomKit TTS modes")
def test_same_engine_can_wait_for_a_full_reply_or_speak_earlier():
    from roomkit.voice.backends.mock import MockVoiceBackend
    from roomkit.voice.pipeline.config import AudioPipelineConfig
    from roomkit.voice.tts import MockTTSProvider

    class SentenceEngine(MockTTSProvider):
        supports_sentence_synthesis = True

    engine = SentenceEngine()
    for enabled in (True, False, True):
        channel = _build_voice_channel(
            None,
            engine,
            MockVoiceBackend(),
            AudioPipelineConfig(),
            None,
            settings={"vc_tts_streaming": enabled},
        )
        assert channel.supports_streaming_delivery is enabled
        assert not engine.supports_streaming_input
