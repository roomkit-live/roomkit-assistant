"""The typed wake phrases: whether they can be listened for, and what recognizes them."""

from __future__ import annotations

from typing import TYPE_CHECKING

from roomkit_assistant.features import WAKE_ENGINE_FEATURES, unavailable_reason
from roomkit_assistant.model_catalog import is_wakeword_model_downloaded, wakeword_model_path

if TYPE_CHECKING:
    from roomkit.voice import WakeWordDetector

# How far from the phrase speech may sound (SherpaOnnxWakeWordConfig).  Measured on
# 11 phrases, 264 synthetic recordings of them and 264 of near phrases: heard
# 222, 232 and 240 times; woken by a near phrase 5, 9 and 40 times (76 at 0.2).
# TinyASR, Cautious and Balanced: heard 90 and 100 of 105 names read by people,
# woken by 71 and 109 of 288 near phrases.
MAX_DISTANCE = {"cautious": 0.0625, "balanced": 0.125, "responsive": 0.16}


def wake_engine(value: object) -> str:
    """The recognizer *value* names, or Kroko for one this version does not know."""
    return value if isinstance(value, str) and value in WAKE_ENGINE_FEATURES else "kroko"


def split_phrases(typed: str) -> list[str]:
    """The phrases in *typed*, separated by commas."""
    return [phrase for part in typed.split(",") if (phrase := " ".join(part.split()))]


def phrase_error(typed: str) -> str | None:
    """Why a phrase in *typed* cannot be listened for, or None. Loads no model."""
    from roomkit.voice import SherpaOnnxWakeWordDetector

    phrases = split_phrases(typed)
    if not phrases:
        return "Type a wake phrase."
    try:
        for phrase in phrases:
            SherpaOnnxWakeWordDetector.validate_phrase(phrase)
    except ValueError as exc:
        reason = str(exc)
        if reason.endswith("is too short"):
            return (
                f"The wake phrase {phrase!r} is too short. "
                "The detector needs at least five sounds. Try adding a word."
            )
        return f"{reason[:1].upper()}{reason[1:]}."
    return None


def not_ready_reason(typed: str, engine: str = "kroko") -> str | None:
    """What is missing to listen for the phrases in *typed* on this computer, or None."""
    if reason := phrase_error(typed) or unavailable_reason(WAKE_ENGINE_FEATURES[engine]):
        return reason
    if not is_wakeword_model_downloaded(engine):
        return "Download the wake word model."
    return None


def load_detector(
    typed: str,
    sensitivity: str,
    denoise: str = "none",
    *,
    engine: str = "kroko",
    cancel_playback: bool = False,
) -> WakeWordDetector:
    """The recognizer of the phrases in *typed*. Blocking: it loads the model."""
    from roomkit_assistant.wakeword.audio import with_noise_suppression

    phrases = split_phrases(typed)
    distance = MAX_DISTANCE.get(sensitivity, MAX_DISTANCE["balanced"])
    directory = wakeword_model_path(engine)
    detector: WakeWordDetector
    if engine == "tinyasr":
        from roomkit_providers.pipeline.wake import TinyAsrWakeWordConfig, TinyAsrWakeWordDetector

        detector = TinyAsrWakeWordDetector.french(
            phrases, TinyAsrWakeWordConfig(max_distance=distance), directory=directory
        )
    else:
        from roomkit.voice import SherpaOnnxWakeWordConfig, SherpaOnnxWakeWordDetector

        detector = SherpaOnnxWakeWordDetector.kroko_fr(
            phrases, SherpaOnnxWakeWordConfig(max_distance=distance), directory=directory
        )
    return with_noise_suppression(detector, denoise, cancel_playback=cancel_playback)
