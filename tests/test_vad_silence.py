"""Voice Channel uses the same end-of-speech delay for both local detectors."""

import pytest

from roomkit_assistant import model_manager
from roomkit_assistant.engine_vc import VoiceChannelMixin


@pytest.mark.parametrize("provider", ["local", "mlx_audio", "azure_mai"])
@pytest.mark.parametrize("value, expected", [("", 600), (" 850 ", 850), ("soon", 600)])
def test_selected_vad_uses_the_shared_silence_setting(monkeypatch, provider, value, expected):
    monkeypatch.setattr(model_manager, "is_vad_model_downloaded", lambda _: True)
    settings = {"vc_vad_model": "silero-vad", "vad_silence_ms": value, "vad_threshold": "0.45"}
    vad = VoiceChannelMixin._build_vc_vad(settings, provider, "cpu")
    assert vad._config.silence_threshold_ms == expected
    assert vad._config.threshold == 0.45


@pytest.mark.parametrize("provider", ["azure_mai", "mlx_audio"])
@pytest.mark.parametrize("value, expected", [("", 600), (" 800 ", 800), ("soon", 600)])
def test_energy_vad_uses_the_shared_silence_setting(provider, value, expected):
    vad = VoiceChannelMixin._build_vc_vad({"vad_silence_ms": value}, provider, "cpu")
    assert type(vad).__name__ == "EnergyVADProvider"
    assert vad._silence_threshold_ms == expected


def test_model_config_with_no_settings_uses_the_assistant_default():
    assert model_manager.build_vad_config("ten-vad").silence_threshold_ms == 600


@pytest.mark.parametrize("value", ["0", "-50", "nan", "inf"])
def test_invalid_silence_cannot_disable_end_detection(value):
    assert model_manager.vad_silence_ms({"vad_silence_ms": value}) == 600
