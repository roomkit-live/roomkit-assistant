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
    assert first == call(converted, "mic")
    assert first.args[0] is converted
    assert raw.sample_rate == rate and len(raw.data) == rate // 25
    if rate == 16000:
        assert converted is raw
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


@pytest.mark.parametrize("mode", ["none", "dpdfnet", "rnnoise"])
def test_without_a_filter_the_model_still_gets_16khz(mode, monkeypatch):
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.return_value = MATCH
    build = Mock(return_value=None)
    if mode == "rnnoise":
        build.side_effect = OSError("Library missing")
    monkeypatch.setattr(engine_audio, "build_denoiser", build)
    detector = with_noise_suppression(recognizer, mode)
    if mode == "none":
        build.assert_not_called()
    else:
        build.assert_called_once_with(mode, 16000)
    frame = AudioFrame(data=bytes(960), sample_rate=24000)
    assert detector.process(frame, "mic") is MATCH
    recognizer.process.assert_called_once()
    assert recognizer.process.call_args.args[0].sample_rate == 16000
    detector.close()


def test_resampling_failure_restarts_at_capture_rate_until_reset(monkeypatch):
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.return_value = None
    detector = with_noise_suppression(recognizer, "none")
    frame = AudioFrame(data=bytes(960), sample_rate=24000)
    detector.process(frame, "mic")
    assert recognizer.process.call_args.args[0].sample_rate == 16000
    recognizer.reset_mock()
    with monkeypatch.context() as patch:
        convert = Mock(side_effect=ValueError)
        patch.setattr(detector._resampler, "resample", convert)
        detector.process(frame, "mic")
        detector.process(frame, "mic")
        convert.assert_called_once()
    assert recognizer.method_calls == [
        call.reset("mic"),
        call.process(frame, "mic"),
        call.process(frame, "mic"),
    ]
    detector.reset("mic")
    detector.process(frame, "mic")
    assert recognizer.process.call_args.args[0].sample_rate == 16000
    detector.close()


@pytest.mark.parametrize("filtered", [False, True])
async def test_wake_replays_original_request_once_in_realtime(qapp, monkeypatch, filtered):
    source = MockCaptureSource(sample_rate=24000)
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.side_effect = lambda frame, stream: (
        MATCH if stream.endswith(":clean") == filtered else None
    )
    denoiser = Mock(spec=DenoiserProvider)
    denoiser.process.side_effect = lambda frame, stream: frame
    build = Mock(return_value=denoiser)
    monkeypatch.setattr(engine_audio, "build_denoiser", build)
    monkeypatch.setattr(phrase, "not_ready_reason", lambda typed: None)
    monkeypatch.setattr(
        "roomkit.voice.SherpaOnnxWakeWordDetector.kroko_fr", lambda *a, **k: recognizer
    )
    mode = "dpdfnet" if filtered else "none"
    listener = build_listener(
        {"wakeword_phrases": "OK Nova", "provider": "openai_live", "denoise": mode}, source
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
        if filtered:
            build.assert_called_once_with("dpdfnet", 16000)
        else:
            build.assert_not_called()
    finally:
        listener.close()
        source.close()
