"""Exercise the optional system reference without opening any audio devices."""

import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from roomkit.voice import WakeWordDetection, WakeWordDetector
from roomkit.voice.audio_frame import AudioFrame
from roomkit.voice.capture import MockCaptureSource
from roomkit.voice.pipeline.denoiser.base import DenoiserProvider
from vc_harness import until

from roomkit_assistant.wakeword import phrase, playback
from roomkit_assistant.wakeword.audio import EnhancedDetector
from roomkit_assistant.wakeword.controller import build_listener

MATCH = WakeWordDetection(phrase="OK Nova", elapsed_ms=620, confidence=0.9)


def mic(index):
    return AudioFrame(
        data=(index + 1).to_bytes(2, "little") * 480,
        sample_rate=24000,
        metadata={"captured_at": 100 + index * 0.02},
    )


def reference(index, channels=2):
    return SimpleNamespace(
        timestamp_ns=100_000_000_000 + index * 20_000_000,
        data=b"\x11\x01" * 320 * channels,
        sample_rate=16000,
        channels=channels,
        sample_width=2,
    )


@pytest.fixture
def devices(monkeypatch):
    # Exercise the original fallback independently of the installed RoomKit version.
    monkeypatch.setattr(playback.playback_filter, "supported", lambda: False)
    fake = SimpleNamespace(
        UnsupportedError=NotImplementedError,
        AudioCapture=Mock(),
        audio_capture_permission=Mock(return_value="granted"),
    )
    monkeypatch.setitem(sys.modules, "roomkit_devices", fake)
    monkeypatch.setattr(playback, "mac_ver", lambda: ("14.2", (), "arm64"))
    return fake


def test_reference_requires_explicit_opt_in(devices, monkeypatch):
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.return_value = None
    monkeypatch.setattr(phrase, "not_ready_reason", lambda *_: None)
    monkeypatch.setattr(
        "roomkit.voice.SherpaOnnxWakeWordDetector.kroko_fr", lambda *a, **k: recognizer
    )
    source = MockCaptureSource(sample_rate=24000)
    listener = build_listener({"wakeword_phrases": "OK Nova"}, source)
    detector = listener._load_detector()
    detector.process(mic(0), "mic")
    recognizer.process.assert_called_once()
    devices.audio_capture_permission.assert_not_called()
    devices.AudioCapture.assert_not_called()
    detector.close()
    source.close()


def test_system_tap_reuses_microphone_timing_and_releases_on_reset(devices):
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.side_effect = lambda frame, key: MATCH if key == "mic:playback" else None
    capture = devices.AudioCapture.return_value
    capture.read.side_effect = [reference(-1), reference(0)]
    detector = EnhancedDetector(recognizer, None, 0, cancel_playback=True)
    devices.AudioCapture.assert_not_called()
    for i in range(3):
        assert detector.process(mic(i), "mic") is None
    assert detector.process(mic(3), "mic") == replace(MATCH, elapsed_ms=680)
    devices.AudioCapture.assert_called_once_with(
        system=True, sample_rate=16000, channels=2, frame_ms=20, buffer_ms=400
    )
    capture.start.assert_called_once_with()
    assert capture.read.call_args_list == [call(timeout=0)] * 2
    original, filtered = recognizer.process.call_args_list[-2:]
    raw, stream = original.args
    assert raw.sample_rate == 16000 and raw.metadata == mic(3).metadata and stream == "mic"
    frame, key = filtered.args
    assert key == "mic:playback" and frame.metadata == mic(0).metadata
    assert frame.sample_rate == 16000 and frame.data != reference(0).data
    detector.reset("mic")
    recognizer.reset.assert_any_call("mic:playback")
    detector.close()
    capture.stop.assert_called_once_with()


def test_combined_match_keeps_streams_separate_and_aligns_replay(devices, monkeypatch):
    from roomkit_assistant.wakeword.echo import PlaybackEcho

    monkeypatch.setattr(PlaybackEcho, "process", lambda self, ref, audio: b"\x33" * 640)
    devices.AudioCapture.return_value.read.side_effect = [reference(i) for i in range(6)]
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.side_effect = lambda frame, key: (
        MATCH if key == "mic:playback:clean" and frame.data == b"\x06" * 640 else None
    )
    denoiser = Mock(spec=DenoiserProvider)

    def suppress(frame, key):
        if key == "mic":
            return frame
        assert key == "mic:playback" and frame.data == b"\x33" * 640
        return replace(frame, data=bytes([frame.metadata["index"] + 1]) * 640)

    denoiser.process.side_effect = suppress
    detector = EnhancedDetector(recognizer, denoiser, 50, cancel_playback=True)
    for i in range(9):
        frame = replace(mic(i), sample_rate=16000, data=bytes(640))
        frame.metadata["index"] = i
        hit = detector.process(frame, "mic")
    assert hit == replace(MATCH, elapsed_ms=620 + 60 + 50)
    detector.reset("mic")
    replay = detector.take_replay()
    # A 50 ms denoiser delay spans two and a half 20 ms input blocks.
    assert replay[100] == b"\x03" * 320 + b"\x04" * 320
    assert replay[100.1] == b"\x33" * 640
    assert len(replay) == 6 and not detector.take_replay()
    denoiser.reset.assert_any_call("mic:playback")
    denoiser.reset.assert_any_call("mic")
    recognizer.reset.assert_any_call("mic:playback:clean")
    detector.close()


def test_combined_filter_error_does_not_disable_the_regular_denoiser(devices, monkeypatch):
    from roomkit_assistant.wakeword.echo import PlaybackEcho

    monkeypatch.setattr(PlaybackEcho, "process", lambda self, ref, audio: b"\x44" * 640)
    devices.AudioCapture.return_value.read.side_effect = [reference(i) for i in range(2)]
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.side_effect = lambda frame, key: (
        MATCH if key == "mic:clean" and frame.metadata["captured_at"] == 100.08 else None
    )
    denoiser = Mock(spec=DenoiserProvider)

    def suppress(frame, key):
        if key == "mic:playback":
            raise RuntimeError("Second denoiser stream unavailable")
        return frame

    denoiser.process.side_effect = suppress
    detector = EnhancedDetector(recognizer, denoiser, 50, cancel_playback=True)
    for i in range(4):
        assert detector.process(mic(i), "mic") is None
    assert detector.process(mic(4), "mic") == replace(MATCH, elapsed_ms=670)
    assert [c.args[1] for c in denoiser.process.call_args_list].count("mic:playback") == 1
    assert not detector.take_replay()
    detector.close()


def test_unavailable_or_silent_reference_is_skipped_and_future_audio_is_kept(devices):
    capture = devices.AudioCapture.return_value
    silent = reference(1)
    silent.data = bytes(1280)
    capture.read.side_effect = [None, silent, reference(5)]
    tap = playback.PlaybackReference()
    frames = [replace(mic(i), sample_rate=16000, data=bytes(640)) for i in range(7)]
    try:
        for frame in frames[:6]:
            assert tap.process(frame) is None
        # The block for 100.1 s is too early to use at 100.04 s, but fits
        # the next microphone block. No additional read is needed.
        result = tap.process(frames[6])
        assert result is not None and result.metadata == mic(3).metadata
        assert capture.read.call_count == 3
    finally:
        tap.close()


@pytest.mark.parametrize("failure", ["denied", "start", "read", "resample"])
def test_failed_capture_never_stops_regular_recognition(devices, failure, monkeypatch):
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.return_value = None
    denoiser = Mock(spec=DenoiserProvider)
    denoiser.process.side_effect = lambda frame, stream: frame
    detector = EnhancedDetector(recognizer, denoiser, 50, cancel_playback=True)
    capture = devices.AudioCapture.return_value
    if failure == "denied":
        devices.audio_capture_permission.return_value = "denied"
    elif failure == "resample":
        monkeypatch.setattr(detector._resampler, "resample", Mock(side_effect=ValueError))
    else:
        getattr(capture, failure).side_effect = OSError("Device lost")
    for i in range(6):
        assert detector.process(mic(i), "mic") is None
    if failure == "resample":
        denoiser.process.assert_not_called()
    else:
        assert denoiser.process.call_count == 6
        devices.audio_capture_permission.assert_called_once_with()
    if failure in ("denied", "resample"):
        devices.AudioCapture.assert_not_called()
    else:
        capture.stop.assert_called_once_with()
    recognizer.process.return_value = MATCH
    assert detector.process(mic(6), "mic") is MATCH
    detector.reset("mic")


async def test_standing_down_releases_tap_and_only_replays_microphone(qapp, monkeypatch, devices):
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.side_effect = lambda frame, key: (
        MATCH if key.endswith(":playback") else None
    )
    monkeypatch.setattr(phrase, "not_ready_reason", lambda *_: None)
    monkeypatch.setattr(
        "roomkit.voice.SherpaOnnxWakeWordDetector.kroko_fr", lambda *a, **k: recognizer
    )
    source = MockCaptureSource(sample_rate=24000)
    listener = build_listener(
        {"wakeword_phrases": "OK Nova", "wakeword_cancel_playback": True}, source
    )
    capture = devices.AudioCapture.return_value
    capture.read.return_value = reference(0)
    marks = []
    listener.detected.connect(marks.append)
    listener.set_enabled(True)
    try:
        await until(lambda: bool(source._subscribers))
        source.feed(mic(0))
        await until(lambda: capture.start.call_count == 1)
        listener.suspend("settings")
        await until(lambda: capture.stop.call_count == 1)
        listener.resume("settings")
        await until(lambda: bool(source._subscribers))
        for i in range(4):
            source.feed(mic(i))
        await until(lambda: len(marks) == 1 and capture.stop.call_count == 2)
        received = []
        sub = source.subscribe(lambda frame: received.append(frame.data), since=marks[0])
        try:
            assert received == [mic(i).data for i in range(4)]
        finally:
            sub.unsubscribe()
    finally:
        listener.close()
        source.close()


@pytest.mark.parametrize("gain", [1.0, 0.03])
def test_echo_attenuates_delayed_playback_and_keeps_an_independent_voice(gain):
    np = pytest.importorskip("numpy")
    from roomkit_assistant.wakeword.echo import PlaybackEcho

    rng = np.random.default_rng(215)
    music = rng.normal(0, 4000, 48000)
    echo = gain * (0.64 * np.roll(music, 832) + 0.2 * np.roll(music, 1184))
    voice = np.zeros_like(music)
    voice[32000:] = gain * 1700 * np.sin(2 * np.pi * 270 * np.arange(16000) / 16000)
    mic_audio = echo + voice
    canceller = PlaybackEcho()
    output = b"".join(
        canceller.process(ref.tobytes(), audio.tobytes())
        for ref, audio in zip(
            music.astype("<i2").reshape(-1, 320),
            mic_audio.astype("<i2").reshape(-1, 320),
            strict=True,
        )
    )
    clean = np.frombuffer(output, "<i2").astype(float)
    assert clean[16000:32000].std() < echo[16000:32000].std() * 0.1
    assert (clean @ voice) / (voice @ voice) > 0.9
    # A muted microphone must stay silent even with a learned speaker path.
    assert canceller.process(music[:320].astype("<i2").tobytes(), bytes(640)) == bytes(640)


def test_independent_playback_does_not_change_the_microphone():
    np = pytest.importorskip("numpy")
    from roomkit_assistant.wakeword.echo import PlaybackEcho

    rng = np.random.default_rng(36)
    canceller = PlaybackEcho()
    for _ in range(100):
        ref, audio = rng.integers(-7000, 7000, size=(2, 320), dtype="<i2")
        assert canceller.process(ref.tobytes(), audio.tobytes()) == audio.tobytes()


@pytest.mark.parametrize("rate", [16000, 24000])
async def test_filtered_match_replays_clean_microphone_once_then_keeps_live_input(
    qapp, devices, monkeypatch, rate
):
    from roomkit_assistant.wakeword.echo import PlaybackEcho
    from roomkit_assistant.wakeword.replay import WakeMicSource

    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.side_effect = lambda frame, key: (
        MATCH if key.endswith(":playback") else None
    )
    monkeypatch.setattr(phrase, "not_ready_reason", lambda *_: None)
    monkeypatch.setattr(
        "roomkit.voice.SherpaOnnxWakeWordDetector.kroko_fr", lambda *a, **k: recognizer
    )
    monkeypatch.setattr(PlaybackEcho, "process", lambda self, ref, audio: bytes(len(audio)))
    devices.AudioCapture.return_value.read.return_value = reference(0)
    source = WakeMicSource(sample_rate=rate)
    listener = build_listener(
        {"wakeword_phrases": "OK Nova", "wakeword_cancel_playback": True}, source
    )
    marks = []
    listener.detected.connect(marks.append)
    listener.set_enabled(True)
    size = rate // 50 * 2
    blocks = [replace(mic(i), sample_rate=rate, data=mic(i).data[:size]) for i in range(6)]
    try:
        await until(lambda: bool(source._subscribers))
        for block in blocks[:4]:
            source._dispatch(block)
        await until(lambda: bool(marks) and devices.AudioCapture.return_value.stop.called)
        source._dispatch(blocks[4])
        received = []
        sub = source.subscribe(received.append, since=marks[0])
        try:
            assert received[0].data == bytes(size)
            assert received[0].sample_rate == rate
            assert received[0].metadata["captured_at"] == blocks[0].metadata["captured_at"]
            assert received[0].metadata["replayed"]
            source._dispatch(blocks[5])
            assert [f.data for f in received[1:]] == [b.data for b in blocks[1:]]
            assert received[-1] == blocks[5]
        finally:
            sub.unsubscribe()
        # The shared backlog and other subscribers always keep the original microphone.
        untouched = []
        source.subscribe(lambda frame: untouched.append(frame.data), since=marks[0]).unsubscribe()
        assert untouched == [b.data for b in blocks]
    finally:
        listener.close()
        source.close()


@pytest.mark.parametrize("error", [NotImplementedError, ValueError])
def test_unsupported_stereo_retries_mono_once(devices, error):
    capture = Mock()
    devices.AudioCapture.side_effect = [error("Stereo not supported"), capture]
    capture.read.return_value = reference(0, channels=1)
    tap = playback.PlaybackReference()
    try:
        assert [c.kwargs["channels"] for c in devices.AudioCapture.call_args_list] == [2, 1]
        for i in range(4):
            result = tap.process(replace(mic(i), sample_rate=16000, data=bytes(640)))
        assert result is not None and result.metadata == mic(0).metadata
    finally:
        tap.close()
    capture.stop.assert_called_once_with()


def test_stereo_tap_cancels_opposing_speakers_and_never_replays_reference(devices):
    import numpy as np

    # A mono downmix would contain only silence.
    rng = np.random.default_rng(29)
    left = rng.integers(-9000, 9000, size=48000, dtype="<i2")
    right = -left
    stereo = np.stack([left, right], axis=1)
    echo = (0.62 * np.roll(left, 832) + 0.21 * np.roll(right, 904)).astype("<i2")
    blocks = []
    for i, samples in enumerate(stereo.reshape(-1, 320, 2)):
        block = reference(i)
        block.data = samples.tobytes()
        blocks.append(block)
    devices.AudioCapture.return_value.read.side_effect = blocks
    tap = playback.PlaybackReference()
    try:
        for i, data in enumerate(echo.reshape(-1, 320)):
            tap.process(replace(mic(i), data=data.tobytes(), sample_rate=16000))
        assert tap.echo_detected
        replay = list(tap.replay(None))
        assert replay and all(len(f.data) == 640 and f.channels == 1 for f in replay)
        assert replay[-1].metadata == mic(146).metadata
        tail = np.frombuffer(b"".join(f.data for f in replay[-50:]), "<i2")
        assert tail.std() < echo.std() * 0.1
    finally:
        tap.close()
    assert not list(tap.replay(None))


@pytest.mark.parametrize("problem", ["gap", "wrong_format", "short", "missing"])
def test_playback_break_resets_recognition_and_replay(devices, monkeypatch, problem):
    from roomkit_assistant.wakeword.echo import PlaybackEcho

    monkeypatch.setattr(PlaybackEcho, "process", lambda self, ref, audio: b"\\x33" * 640)
    broken = reference(1)
    if problem == "gap":
        broken = reference(2)
    elif problem == "wrong_format":
        broken.sample_rate = 8000
    elif problem == "short":
        broken.data = bytes(640)
    else:
        broken = None
    devices.AudioCapture.return_value.read.side_effect = [reference(0), broken, reference(3)]
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.return_value = None
    detector = EnhancedDetector(recognizer, None, 0, cancel_playback=True)
    try:
        for i in range(4):
            assert detector.process(mic(i), "mic") is None
        ref = detector._references["mic"]
        assert ref.echo_detected and list(ref.replay(None))
        assert detector.process(mic(4), "mic") is None
        assert not ref.echo_detected and not list(ref.replay(None))
        recognizer.reset.assert_any_call("mic:playback")
        recognizer.reset.assert_any_call("mic:playback:clean")
        assert detector.process(mic(5), "mic") is None
        assert ref.echo_detected
        assert [f.metadata for f in ref.replay(None)] == [mic(2).metadata]
        assert sum(c.args[1] == "mic" for c in recognizer.process.call_args_list) == 6
    finally:
        detector.close()


def test_stereo_keeps_its_delay_when_correlated_channels_change_dominance():
    import numpy as np

    from roomkit_assistant.wakeword.echo import PlaybackEcho

    rng = np.random.default_rng(32)
    left = rng.normal(0, 3400, 64000)
    # Both sides carry the same instrument with a short stereo delay. The
    # first speaker is always audible, even when the second peak gets louder.
    right = np.roll(left, 180) + rng.normal(0, 550, len(left))
    stereo = np.stack([left, right], axis=1)
    echo = np.roll(left, 832) * 0.58 + np.roll(right, 872) * 0.27
    gain = np.repeat([0.8, 1.2] * 10, 3200)
    capture = (echo * gain).astype("<i2")
    canceller = PlaybackEcho(2)
    result = []
    delays = []
    for block, audio in zip(
        stereo.astype("<i2").reshape(-1, 320, 2), capture.reshape(-1, 320), strict=True
    ):
        result.append(canceller.process(block.tobytes(), audio.tobytes()))
        delays.append(canceller.delay_ms)
    tail = np.frombuffer(b"".join(result[100:]), "<i2")
    assert tail.std() < 0.15 * capture[32000:].std()
    assert len(set(delays[30:])) == 1


def test_stereo_follows_an_actual_change_of_output_delay():
    import numpy as np

    from roomkit_assistant.wakeword.echo import PlaybackEcho

    rng = np.random.default_rng(2026)
    canceller = PlaybackEcho(2)
    for lag in (832, 1248):
        stereo = rng.integers(-6500, 6500, (32000, 2), dtype="<i2")
        echo = np.roll(stereo[:, 0], lag)
        for block, audio in zip(stereo.reshape(-1, 320, 2), echo.reshape(-1, 320), strict=True):
            canceller.process(block.tobytes(), audio.tobytes())
        assert canceller.delay_ms == lag / 16


def test_music_pause_finishes_a_phrase_then_releases_the_filter():
    from roomkit_assistant.wakeword.echo import PlaybackPath

    path = PlaybackPath(2)
    mic_data = bytes(640)
    assert path.process(bytes(1280), mic_data) is None
    assert path.process(reference(0).data, mic_data) == mic_data
    for _ in range(74):
        assert path.process(bytes(1280), mic_data) == mic_data
    assert path.process(bytes(1280), mic_data) is None
    assert not path.running and not path.confirmed
    assert path.process(reference(1).data, mic_data) == mic_data


def test_residual_wake_replays_aligned_speech_and_retains_the_last_block(devices, monkeypatch):
    from roomkit_assistant.wakeword.echo import PlaybackEcho
    from roomkit_assistant.wakeword.residual import ResidualSuppressor

    monkeypatch.setattr(PlaybackEcho, "process", lambda self, ref, audio: b"\x33" * 640)
    delayed = iter([bytes(640), b"\x41" * 640, b"\x42" * 640])
    monkeypatch.setattr(ResidualSuppressor, "process", lambda self, raw, clean: next(delayed))
    devices.AudioCapture.return_value.read.side_effect = [reference(i) for i in range(3)]
    recognizer = Mock(spec=WakeWordDetector)
    recognizer.process.side_effect = lambda frame, key: (
        MATCH if key == "mic:playback:residual" and frame.data == b"\x42" * 640 else None
    )
    detector = EnhancedDetector(recognizer, None, 0, cancel_playback=True)
    try:
        for i in range(6):
            hit = detector.process(replace(mic(i), sample_rate=16000, data=bytes(640)), "mic")
        assert hit == replace(MATCH, elapsed_ms=620 + 60 + 20)
        assert recognizer.process.call_args.args[0].metadata == mic(1).metadata
        detector.reset("mic")
        recognizer.reset.assert_any_call("mic:playback:residual")
        assert detector.take_replay() == {
            100: b"\x41" * 640,
            100.02: b"\x42" * 640,
            100.04: b"\x33" * 640,
        }
        assert not detector.take_replay()
    finally:
        detector.close()


@pytest.mark.parametrize("failure", ["filter", "decoder"])
def test_residual_error_keeps_stereo_and_raw_paths(devices, monkeypatch, failure):
    from roomkit_assistant.wakeword.echo import PlaybackEcho
    from roomkit_assistant.wakeword.residual import ResidualSuppressor

    monkeypatch.setattr(PlaybackEcho, "process", lambda self, ref, audio: b"\x33" * 640)
    failed = Mock(side_effect=RuntimeError("unavailable"))
    if failure == "filter":
        monkeypatch.setattr(ResidualSuppressor, "process", failed)
    devices.AudioCapture.return_value.read.side_effect = [reference(i) for i in range(5)]
    recognizer = Mock(spec=WakeWordDetector)

    def detect(frame, key):
        if key == "mic:playback:residual":
            failed()
        if key == "mic:playback" and frame.metadata["captured_at"] == 100.08:
            return MATCH
        return None

    recognizer.process.side_effect = detect
    detector = EnhancedDetector(recognizer, None, 0, cancel_playback=True)
    try:
        for i in range(8):
            hit = detector.process(mic(i), "mic")
        assert hit == replace(MATCH, elapsed_ms=680)
        failed.assert_called_once()
        assert sum(c.args[1] == "mic" for c in recognizer.process.call_args_list) == 8
        assert detector.take_replay()
    finally:
        detector.close()
