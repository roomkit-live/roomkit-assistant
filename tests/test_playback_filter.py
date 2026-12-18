"""Exercise the public playback profile with synthetic, timestamped microphone audio."""

from __future__ import annotations

import sys
import threading
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from roomkit.voice import AudioFrame, WakeWordDetection, WakeWordDetector
from roomkit.voice.capture import MockCaptureSource
from roomkit.voice.pipeline import DenoiserProvider, VADEvent, VADEventType, VADProvider

from roomkit_assistant import playback_filter, session_playback
from roomkit_assistant.dictation_playback import PlaybackDictationBackend
from roomkit_assistant.wakeword import playback
from roomkit_assistant.wakeword.audio import EnhancedDetector

sdk = pytest.mark.skipif(not playback_filter.supported(), reason="Playback SDK required")


def mic(i: int, rate: int = 16000) -> AudioFrame:
    return AudioFrame(
        (i + 1).to_bytes(2, "little") * (rate // 50),
        sample_rate=rate,
        metadata={"captured_at": 100 + i / 50},
    )


class Tap:
    channels = 2
    discontinuity = False

    def __init__(self):
        self.times = []
        self.closes = 0
        self.thread_ids = []
        self.samples = {}

    def read(self, ns):
        self.times.append(ns)
        self.thread_ids.append(threading.get_ident())
        return self.samples.get(ns)

    def close(self):
        self.closes += 1


@pytest.fixture
def tap(monkeypatch):
    fake = Tap()
    # PlaybackReference imports this exception even when the system tap is simulated.
    devices = SimpleNamespace(UnsupportedError=NotImplementedError)
    monkeypatch.setitem(sys.modules, "roomkit_devices", devices)
    monkeypatch.setattr(playback, "available", lambda: True)
    monkeypatch.setattr(playback, "permission_denied", lambda: False)
    monkeypatch.setattr(playback, "SystemPlayback", lambda channels: fake)
    return fake


def test_standby_consent_does_not_enable_sessions(monkeypatch):
    check = Mock(side_effect=AssertionError("standby consent is separate"))
    monkeypatch.setattr(playback, "available", check)
    assert not session_playback.enabled({"wakeword_cancel_playback": True})
    denoiser, vad = Mock(), Mock()
    assert session_playback.voice_processing({}, denoiser, vad) == (denoiser, vad)
    check.assert_not_called()


def test_older_sdk_keeps_original_processing(monkeypatch, tap):
    monkeypatch.setattr(playback_filter, "supported", lambda: False)
    settings = {"cancel_playback": True, "denoise": "dpdfnet"}
    denoiser, vad = Mock(), Mock()
    assert not session_playback.enabled(settings)
    assert session_playback.voice_processing(settings, denoiser, vad) == (denoiser, vad)


def test_denied_access_leaves_the_selected_audio_processing_in_place(monkeypatch, tap):
    monkeypatch.setattr(playback_filter, "supported", lambda: True)
    monkeypatch.setattr(playback, "permission_denied", lambda: True)
    assert "Privacy" in session_playback.unavailable_reason()
    assert not session_playback.enabled({"cancel_playback": True})
    assert tap.times == []


@sdk
@pytest.mark.parametrize("rate", [16000, 24000])
@pytest.mark.parametrize("count", [1, 5, 12])
def test_reference_loss_and_end_of_input_preserve_every_sample(rate, count, tap):
    stage = playback_filter.PlaybackFilter(tap, "test")
    frames = [mic(i, rate) for i in range(count)]
    outputs = [out for f in frames if (out := stage.push(f)) is not None]
    assert len(outputs) == max(0, count - 6)
    outputs.extend(stage.finish())
    assert outputs == frames and not stage.finish()
    assert tap.times == [round(f.metadata["captured_at"] * 1e9) for f in frames]
    stage.close()
    assert tap.closes == 1


@sdk
def test_lost_tap_does_not_repeat_or_drop_speech(tap):
    tap.read = Mock(side_effect=[None, OSError("device lost")])
    stage = playback_filter.PlaybackFilter(tap, "test")
    frames = [mic(i) for i in range(15)]
    result = [out for frame in frames if (out := stage.push(frame)) is not None]
    result.extend(stage.finish())
    stage.close()
    assert result == frames
    assert tap.closes == 1 and tap.read.call_count == 2


@sdk
def test_wake_hit_compensates_both_delays_and_replays_recognition_audio(tap):
    import numpy as np

    rng = np.random.default_rng(53)
    stereo = rng.integers(-7000, 7001, size=(74, 320, 2), dtype=np.int16)
    raw = []
    for i, block in enumerate(stereo):
        tap.samples[100_000_000_000 + i * 20_000_000] = AudioFrame(block.tobytes(), channels=2)
        data = stereo[i - 3, :, 1].tobytes() if i >= 3 else bytes(640)
        raw.append(replace(mic(i), data=data))

    heard = {}
    match = WakeWordDetection(phrase="Example", elapsed_ms=600, confidence=0.95)

    def detect(frame, stream):
        if stream == "mic:playback":
            heard[frame.metadata["captured_at"]] = frame.data
        if stream == "mic:playback:clean" and frame.metadata == raw[60].metadata:
            return match
        return None

    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.side_effect = detect
    denoiser = Mock(spec=DenoiserProvider)
    denoiser.process.side_effect = lambda frame, key: replace(frame, data=b"\x21" * 640)
    detector = EnhancedDetector(recognizer, denoiser, 50, cancel_playback=True)
    for i, frame in enumerate(raw):
        if hit := detector.process(frame, "mic"):
            assert i == 66 and hit == replace(match, elapsed_ms=770)
            break
    else:
        pytest.fail("No hit on the detection copy")
    detector.reset("mic")
    replay = detector.take_replay()
    assert replay == heard
    assert tap.closes == 1
    data = replay[raw[60].metadata["captured_at"]]
    assert np.linalg.norm(np.frombuffer(data, "<i2")) < 0.3 * np.linalg.norm(stereo[57, :, 1])
    detector.close()


@sdk
def test_vad_uses_a_copy_and_keeps_the_recognition_samples(tap):
    denoiser = Mock(spec=DenoiserProvider)
    denoiser.process.side_effect = lambda frame, key: replace(frame, data=b"\x55" * 640)
    vad = Mock(spec=VADProvider)
    vad.process.return_value = VADEvent(type=VADEventType.SPEECH_END, audio_bytes=b"\x55" * 640)
    stage, detector = session_playback.voice_processing(
        {"cancel_playback": True, "denoise": "dpdfnet"}, denoiser, vad
    )
    for i in range(12):
        out = stage.process(mic(i), "mic")
        event = detector.process(out, "mic")
    assert vad.process.call_args.args[0].data == b"\x55" * 640
    assert out.data == mic(5).data
    assert event.audio_bytes == mic(2).data[320:] + mic(3).data[:320]
    detector.close()
    stage.close()
    assert tap.closes == 1
    denoiser.close.assert_called_once()


@sdk
@pytest.mark.parametrize("rate", [16000, 24000])
async def test_dictation_drains_after_device_stop_off_the_loop(rate, tap):
    source = MockCaptureSource(sample_rate=rate)
    source.start()
    backend = PlaybackDictationBackend(
        source=source, input_sample_rate=rate, output_sample_rate=rate, block_duration_ms=20
    )
    received = []
    backend.on_audio_received(lambda session, frame: received.append(frame.data))
    session = await backend.connect("room", "user", "stt")
    try:
        await backend.start_listening(session)
        frames = [mic(i, rate) for i in range(10)]
        for frame in frames:
            source.feed(frame)
        await backend.stop_listening(session)
        assert received == [f.data for f in frames]
        assert tap.times and threading.get_ident() not in tap.thread_ids
    finally:
        await backend.close()
        source.close()
    assert tap.closes == 1


def test_playback_switch_is_separate_and_saved_without_opening_a_tap(qapp, monkeypatch):
    from roomkit_assistant.widgets.settings.audio_processing import AudioSettings

    monkeypatch.setattr(session_playback, "unavailable_reason", lambda: None)
    open_tap = Mock(side_effect=AssertionError("Settings must never open audio capture"))
    monkeypatch.setattr(playback, "SystemPlayback", open_tap)
    page = AudioSettings({"wakeword_cancel_playback": True}, ([], []))
    assert page.cancel_playback.isEnabled() and not page.cancel_playback.isChecked()
    page.cancel_playback.setChecked(True)
    values = page.get_settings()
    assert values["cancel_playback"] is True and not values["lower_other_apps"]
    monkeypatch.setattr(session_playback, "unavailable_reason", lambda: "Missing SDK")
    assert not AudioSettings({}, ([], [])).cancel_playback.isEnabled()
    restored = AudioSettings(values, ([], []))
    assert restored.cancel_playback.isEnabled()
    restored.cancel_playback.setChecked(False)
    assert restored.get_settings()["cancel_playback"] is False
    open_tap.assert_not_called()


@sdk
def test_realtime_keeps_provider_aec_and_skips_joined_calls(qapp, monkeypatch, tap):
    from roomkit_assistant import engine_realtime
    from roomkit_assistant.engine import Engine

    engine = Engine()
    settings = {"api_key": "test-key", "provider": "gemini", "cancel_playback": True}
    normal = engine._build_realtime_media(settings, "gemini", "webrtc")
    assert normal.pipeline.aec is not None
    assert isinstance(normal.pipeline.denoiser, session_playback.SessionPlayback)
    assert not tap.times
    stage = normal.pipeline.denoiser
    for i in range(7):
        result = stage.process(mic(i, normal.sample_rate), "mic")
    assert result.data == mic(0, normal.sample_rate).data
    assert result.metadata == mic(6, normal.sample_rate).metadata
    stage.reset("mic")
    stage.close()
    assert tap.closes == 1

    engine._call_apps = ["test-call"]
    monkeypatch.setattr(engine_realtime, "build_call_backend", Mock())
    call = engine._build_realtime_media(settings, "gemini", "none")
    assert call.pipeline is None or call.pipeline.denoiser is None


@sdk
def test_denied_permission_keeps_the_live_microphone_and_does_not_retry(monkeypatch):
    fail = Mock(side_effect=PermissionError("denied"))
    monkeypatch.setattr(playback, "SystemPlayback", fail)
    stage = session_playback.SessionPlayback(None)
    for i in range(10):
        assert stage.process(mic(i), "mic") == mic(i)
    fail.assert_called_once()
    stage.close()


@sdk
async def test_cancelled_dictation_releases_the_tap_without_flushing(tap):
    import asyncio

    source = MockCaptureSource()
    source.start()
    backend = PlaybackDictationBackend(source=source, input_sample_rate=16000)
    received = []
    backend.on_audio_received(lambda session, frame: received.append(frame.data))
    session = await backend.connect("room", "user", "stt")
    try:
        await backend.start_listening(session)
        for i in range(4):
            source.feed(mic(i))
        async with asyncio.timeout(2):
            while not tap.times:
                await asyncio.sleep(0.001)
        await backend.disconnect(session)
        assert received == []
        assert tap.closes == 1
    finally:
        await backend.close()
        source.close()


@sdk
def test_gemini_rate_keeps_block_size_and_suppresses_delayed_stereo_echo(tap):
    import numpy as np
    from roomkit.voice.pipeline.resampler import SincResamplerProvider

    stereo = np.random.default_rng(53).integers(-7000, 7001, size=(80, 320, 2), dtype=np.int16)
    source = SincResamplerProvider()
    stage = session_playback.SessionPlayback(None)
    before, after = [], []
    try:
        for i, block in enumerate(stereo):
            tap.samples[100_000_000_000 + i * 20_000_000] = AudioFrame(block.tobytes(), channels=2)
            data = stereo[i - 3, :, 1].tobytes() if i >= 3 else bytes(640)
            frame = source.resample(replace(mic(i), data=data), 24000, 1, 2, "convert")
            output = stage.process(frame, "live")
            assert output.sample_rate == 24000 and len(output.data) == 960
            if i >= 60:
                before.extend(np.frombuffer(frame.data, "<i2"))
                after.extend(np.frombuffer(output.data, "<i2"))
        assert np.linalg.norm(after) < 0.3 * np.linalg.norm(before)
    finally:
        source.close()
        stage.close()
