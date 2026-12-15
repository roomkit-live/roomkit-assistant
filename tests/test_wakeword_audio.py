"""Noise suppression is confined to a second wake word stream."""

from dataclasses import replace
from unittest.mock import Mock, call

import pytest
from roomkit.voice import WakeWordDetection, WakeWordDetector
from roomkit.voice.audio_frame import AudioFrame
from roomkit.voice.capture import MockCaptureSource
from roomkit.voice.pipeline.denoiser.base import DenoiserProvider
from vc_harness import until

from roomkit_assistant import engine_audio
from roomkit_assistant.wakeword import phrase
from roomkit_assistant.wakeword.audio import EnhancedDetector, with_noise_suppression
from roomkit_assistant.wakeword.controller import build_listener

MATCH = WakeWordDetection(phrase="OK Nova", elapsed_ms=620, confidence=0.9)


@pytest.mark.parametrize("rate", [16000, 24000, 48000])
def test_wake_filter_uses_its_native_rate_without_changing_capture(rate):
    raw = AudioFrame(data=b"\x11\x01" * (rate // 50), sample_rate=rate)
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.side_effect = [None, MATCH]
    denoiser = Mock(spec=DenoiserProvider)
    denoiser.process.side_effect = lambda frame, stream: replace(frame, data=bytes(640))
    detector = EnhancedDetector(recognizer, denoiser, 50)
    match = detector.process(raw, "mic")
    assert match == replace(MATCH, elapsed_ms=670)
    converted, stream = denoiser.process.call_args.args
    assert stream == "mic" and converted.sample_rate == 16000 and len(converted.data) == 640
    first, second = recognizer.process.call_args_list
    assert first == call(raw, "mic")
    assert second.args[0].sample_rate == 16000 and second.args[0].data == bytes(640)
    assert second.args[1] != "mic"
    detector.reset("mic")
    assert recognizer.reset.call_args_list == [call("mic"), call(second.args[1])]
    denoiser.reset.assert_called_once_with("mic")
    detector.close()
    recognizer.close.assert_called_once()
    denoiser.close.assert_called_once()


def test_clean_speech_does_not_wait_for_the_filter():
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.return_value = MATCH
    denoiser = Mock(spec=DenoiserProvider)
    detector = EnhancedDetector(recognizer, denoiser, 50)
    assert detector.process(AudioFrame(data=bytes(640)), "mic") is MATCH
    denoiser.process.assert_not_called()


def test_filter_failure_leaves_original_recognition_running():
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.side_effect = [None, None, MATCH]
    denoiser = Mock(spec=DenoiserProvider)
    denoiser.process.side_effect = RuntimeError("Filter lost")
    detector = EnhancedDetector(recognizer, denoiser, 50)
    frame = AudioFrame(data=bytes(640))
    assert detector.process(frame, "mic") is None
    assert detector.process(frame, "mic") is None
    assert detector.process(frame, "mic") is MATCH
    denoiser.process.assert_called_once()


def test_unavailable_or_disabled_filter_keeps_the_original_detector(monkeypatch):
    recognizer = Mock(spec=WakeWordDetector)
    build = Mock(return_value=None)
    monkeypatch.setattr(engine_audio, "build_denoiser", build)
    assert with_noise_suppression(recognizer, "none") is recognizer
    build.assert_not_called()
    assert with_noise_suppression(recognizer, "dpdfnet") is recognizer
    build.assert_called_once_with("dpdfnet", 16000)
    build.side_effect = OSError("Library missing")
    assert with_noise_suppression(recognizer, "rnnoise") is recognizer


async def test_filtered_wake_replays_original_request_once_in_realtime(qapp, monkeypatch):
    source = MockCaptureSource(sample_rate=24000)
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.side_effect = lambda frame, stream: (
        MATCH if frame.sample_rate == 16000 else None
    )
    denoiser = Mock(spec=DenoiserProvider)
    denoiser.process.side_effect = lambda frame, stream: frame
    build = Mock(return_value=denoiser)
    monkeypatch.setattr(engine_audio, "build_denoiser", build)
    monkeypatch.setattr(phrase, "not_ready_reason", lambda typed: None)
    monkeypatch.setattr(
        "roomkit.voice.SherpaOnnxWakeWordDetector.kroko_fr", lambda *a, **k: recognizer
    )
    listener = build_listener(
        {"wakeword_phrases": "OK Nova", "provider": "openai_live", "denoise": "dpdfnet"}, source
    )
    marks = []
    listener.detected.connect(marks.append)
    listener.set_enabled(True)
    try:
        await until(lambda: bool(source._subscribers))
        audio = source.feed_blocks(2, fill=5)
        await until(lambda: bool(marks))
        audio += source.feed_blocks(3, fill=7)
        assert len(marks) == 1 and not listener.listening
        received = []
        sub = source.subscribe(lambda frame: received.append(frame.data), since=marks[0])
        try:
            assert received == audio
        finally:
            sub.unsubscribe()
        build.assert_called_once_with("dpdfnet", 16000)
    finally:
        listener.close()
        source.close()
