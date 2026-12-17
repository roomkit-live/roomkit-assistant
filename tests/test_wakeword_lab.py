"""Deterministic comparisons without audio devices, cloud services or speech models."""

import json
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from roomkit.voice import WakeWordDetector
from roomkit.voice.audio_frame import AudioFrame
from roomkit.voice.pipeline.denoiser.base import DenoiserProvider

from roomkit_assistant.wakeword.echo import PlaybackPath
from roomkit_assistant.wakeword.lab import sources
from roomkit_assistant.wakeword.lab.__main__ import measure
from roomkit_assistant.wakeword.lab.comparison import Comparison, Observation, Pair
from roomkit_assistant.wakeword.lab.protocol import WARMUP, Condition, Score
from roomkit_assistant.wakeword.lab.report import save
from roomkit_assistant.wakeword.lab.visual import CueWindow


def test_stereo_cancels_different_speaker_paths_and_preserves_near_speech():
    rng = np.random.default_rng(241)
    music = rng.normal(0, 3600, (48000, 2)).astype("<i2")
    echo = 0.62 * np.roll(music[:, 0], 832) - 0.31 * np.roll(music[:, 1], 880)
    voice = np.zeros_like(echo)
    voice[32000:] = 2000 * np.sin(np.arange(16000) * 0.2)
    path = PlaybackPath(2)
    output = []
    for ref, mic in zip(
        music.reshape(-1, 320, 2), (echo + voice).astype("<i2").reshape(-1, 320), strict=True
    ):
        output.append(path.process(ref.tobytes(), mic.tobytes()))
    audio = np.frombuffer(b"".join(output), "<i2").astype(float)
    assert path.delay_ms == 52.0
    assert audio[16000:32000].std() < echo[16000:32000].std() * 0.1
    assert audio @ voice / (voice @ voice) > 0.90
    path.reset()
    assert path.delay_ms is None


def test_stereo_handles_identical_speakers_and_rejects_truncated_reference():
    path = PlaybackPath(2)
    frames = sources.simulate(Condition("mac", "near", 1), np.ones(32))
    with np.errstate(all="raise"):
        for _ in range(100):
            frame = next(frames).mic
            data = np.repeat(np.frombuffer(frame.data, "<i2"), 2).tobytes()
            output = path.process(data, frame.data)
    assert np.frombuffer(output, "<i2").std() < 0.2 * np.frombuffer(frame.data, "<i2").std()
    assert path.confirmed
    assert path.process(data[:640], frame.data) is None
    assert not path.confirmed and not path.running


@pytest.mark.parametrize("interval", [4, 5])
def test_scoring_counts_overlapping_detections_once_and_separates_false_wakes(tmp_path, interval):
    plan = Condition("mac", "far", 2, interval)
    window = interval * 50
    assert plan.blocks == 100 + 4 * window
    score = Score(plan, ["raw", "mono", "stereo"])
    hit = {
        0: {"stereo"},
        WARMUP: {"raw"},
        WARMUP + window + 4: {"raw", "stereo"},
        WARMUP + window + 5: {"mono"},
        WARMUP + window + 6: {"raw"},
        WARMUP + 2 * window: {"stereo"},
        plan.blocks - 1: {"stereo"},
    }
    with pytest.raises(ValueError, match="Incomplete"):
        score.report()
    for i in range(plan.blocks):
        power = {"raw": 0.01 if plan.window(i) in (0, 3) else 0.5, "reference": 0.05}
        score.add(Observation(power, frozenset(hit.get(i, ())), {"stereo": 52}, False))
    result = score.report()
    assert result["warmup_ms"] == 2000
    assert result["window_ms"] == interval * 1000
    assert result["combinations"]["mono_baseline"]["cue_to_first_ms"] == [100, None]
    assert result["combinations"]["current"]["cue_to_first_ms"] == [100, 20]
    assert result["combinations"]["all_paths"]["hits"] == 2
    assert result["combinations"]["all_paths"]["false_windows"] == 2
    assert result["ambient_dbfs"]["raw"] == -20.0
    assert result["playback_delay_ms"]["stereo"] == 52
    assert result["warnings"] == []
    dest = tmp_path / "output.json"
    save(dest, [result], simulated=True, denoise="none", sensitivity="balanced")
    assert json.loads(dest.read_text())["conditions"] == [result]
    with pytest.raises(FileExistsError):
        save(dest, [], simulated=False, denoise="none", sensitivity="balanced")


@pytest.mark.parametrize("scenario", ["room", "quiet", "mac"])
def test_capture_lifetime_and_system_tap_scope(scenario, monkeypatch):
    source = Mock()
    consumer = []
    source.subscribe.side_effect = lambda callback: consumer.append(callback) or Mock()

    def start():
        for i in range(5):
            consumer[0](
                AudioFrame(
                    data=bytes(960),
                    sample_rate=24000,
                    metadata={"captured_at": time.monotonic() - 0.1 + i * 0.02},
                )
            )

    source.start.side_effect = start
    tap = Mock()
    tap.return_value.read.side_effect = lambda ns: SimpleNamespace(
        data=bytes(1280), timestamp_ns=ns
    )
    tap.return_value.discontinuity = False
    monkeypatch.setattr(sources, "SystemPlayback", tap)
    monkeypatch.setattr(sources, "LocalMicSource", lambda **kwargs: source)
    stream = sources.capture(Condition(scenario, "near", 1), None)
    tap.assert_not_called()
    pair = next(stream)
    stream.close()
    source.close.assert_called_once()
    if scenario == "mac":
        assert pair.reference is not None and pair.reference.channels == 2
        tap.assert_called_once_with(channels=2)
        tap.return_value.close.assert_called_once()
    else:
        assert pair.reference is None
        tap.assert_not_called()


def test_aborting_measurement_releases_capture_and_filters():
    cleaned = []

    def audio():
        try:
            yield Pair(AudioFrame(data=bytes(640)))
        finally:
            cleaned.append("closed")

    detector = Mock(spec=WakeWordDetector)
    detector.process.side_effect = KeyboardInterrupt
    comparison = Comparison(detector, None, False)
    with pytest.raises(KeyboardInterrupt):
        measure(Condition("quiet", "near", 1), comparison, audio(), live=True)
    assert cleaned == ["closed"]
    detector.reset.assert_called_with("raw")


def test_separate_decoders_get_only_microphone_signals_and_missing_tap_is_reported():
    detector = Mock(spec=WakeWordDetector)
    detector.process.return_value = None
    denoiser = Mock(spec=DenoiserProvider)
    denoiser.process.side_effect = lambda frame, key: replace(frame, data=bytes(len(frame.data)))
    comparison = Comparison(detector, denoiser, True)
    pair = Pair(
        AudioFrame(data=bytes(960), sample_rate=24000),
        AudioFrame(data=b"\x21\x01" * 640, channels=2),
    )
    observation = comparison.process(pair)
    assert len(comparison.names) == 8
    # No echo has been confirmed in a silent mic. Avoid a second denoise pass.
    assert {c.args[1] for c in detector.process.call_args_list} == {
        "raw",
        "raw+noise",
        "mono",
        "stereo",
    }
    assert all(c.args[0].data == bytes(640) for c in detector.process.call_args_list)
    assert all(c.args[0].sample_rate == 16000 for c in detector.process.call_args_list)
    assert observation.power["reference"] > 0
    missing = comparison.process(Pair(pair.mic))
    assert set(missing.power) == {"raw", "raw+noise"}
    plan = Condition("mac", "far", 1)
    score = Score(plan, comparison.names)
    for _ in range(plan.blocks):
        score.add(missing)
    assert score.report()["warnings"]
    comparison.close()


def test_cues_guide_one_utterance_per_window_and_allow_escape(qapp):
    condition = Condition("mac", "far", 2, interval=4)
    window = 200
    prompt = CueWindow("OK Nova")
    try:
        prompt.start(condition)
        assert prompt.title.text() == "Stay quiet"
        prompt.tick(WARMUP + window)
        assert prompt.title.text() == "OK Nova"
        prompt.tick(WARMUP + window + 100)
        assert prompt.title.text() == "Stay quiet"
        prompt.tick(condition.blocks)
        assert prompt.header.text() == "Microphone off"
        assert prompt.progress.value() == condition.blocks
        prompt.reject()
        with pytest.raises(KeyboardInterrupt):
            prompt.tick(condition.blocks)
    finally:
        prompt.close()


def test_residual_filter_preserves_unrelated_microphone_with_one_block_delay():
    from roomkit_assistant.wakeword.residual import ResidualSuppressor

    signal = np.random.default_rng(2026).integers(-8000, 8000, (40, 320), dtype="<i2")
    suppressor = ResidualSuppressor()
    previous = bytes(640)
    for block in signal:
        data = block.tobytes()
        assert suppressor.process(data, data) == previous
        previous = data


def test_extra_denoise_on_residual_is_experimental_and_separate_from_listener():
    names = ["raw", "mono", "stereo", "residual", "residual+noise"]
    plan = Condition("mac", "far", 1, interval=4)
    score = Score(plan, names)
    for index in range(plan.blocks):
        matches = frozenset(["residual+noise"]) if plan.window(index) == 1 else frozenset()
        score.add(Observation({"reference": 0.05, "raw": 0.01}, matches, {}, False))
    result = score.report()
    assert result["combinations"]["current"]["hits"] == 0
    assert result["combinations"]["mono_baseline"]["hits"] == 0
    assert result["combinations"]["with_extra_denoise"]["hits"] == 1
    assert [window["raw"] for window in result["window_dbfs"]] == [-20.0] * 3


def test_compression_comparison_keeps_the_current_path_and_resets_both_sides():
    detector = Mock(spec=WakeWordDetector)
    detector.process.return_value = None
    baseline = Comparison(detector, None, True)
    candidate = Comparison(detector, None, True, compare_compression=True)
    try:
        plan = Condition("mac", "far", 1, 4)
        samples = sources.simulate(plan, np.ones(10), compress_speakers=True)
        levels = []
        for i in range(WARMUP + 40):
            pair = next(samples)
            original = baseline.process(pair)
            observed = candidate.process(pair)
            for name in ("raw", "stereo", "residual", "reference"):
                assert original.power.get(name) == observed.power.get(name)
            if i >= WARMUP:
                levels.append(observed.power)
        # The quiet control contains only distorted playback and ambient noise.
        assert sum(row["compressed"] for row in levels) < 0.5 * sum(
            row["stereo"] for row in levels
        )
        assert {"compressed", "compressed_residual"} <= observed.power.keys()
        assert "mono" not in observed.power
        assert all(c.args[0].channels == 1 for c in detector.process.call_args_list)
        detector.reset.reset_mock()
        gap = candidate.process(replace(pair, discontinuity=True))
        assert set(gap.power) == {"raw", "reference", "side"}
        assert {c.args[0] for c in detector.reset.call_args_list} == {
            "stereo",
            "residual",
            "compressed",
            "compressed_residual",
        }
        assert not candidate.process(next(samples)).delays_ms
    finally:
        baseline.close()
        candidate.close()


def test_compression_report_scores_shared_and_exclusive_hits(tmp_path, capsys):
    from roomkit_assistant.wakeword.lab.report import display

    plan = Condition("mac", "far", 3, 4)
    score = Score(plan, ["raw", "stereo", "compressed", "compressed+noise", "compressed_residual"])
    names = {1: ["raw"], 2: ["stereo"], 3: ["compressed+noise"], 4: ["compressed_residual"]}
    for i in range(plan.blocks):
        slot = plan.window(i)
        power = {"raw": 0.01, "reference": 0.05, "stereo": 0.001}
        power["compressed"] = 0.0001 if slot == 3 else 0.005
        hits = frozenset(names.get(slot, ())) if i % plan.window_blocks == 0 else frozenset()
        score.add(Observation(power, hits, {}, False))
    result = score.report()
    scores = result["combinations"]
    assert scores["current"]["cue_to_first_ms"] == [2020, 2020, None]
    assert scores["alternative"]["cue_to_first_ms"] == [2020, None, 2020]
    assert scores["adaptive"]["hits"] == 3
    assert scores["adaptive"]["false_windows"] == 0
    assert scores["current"]["false_windows"] == 0
    assert scores["alternative"]["false_windows"] == 1
    assert scores["all_paths"]["hits"] == 3
    display(result)
    output = capsys.readouterr().out
    assert "Only alternative" in output and "Only current" in output
    dest = tmp_path / "comparison.json"
    save(dest, [result], simulated=True, denoise="dpdfnet", sensitivity="balanced")
    assert json.loads(dest.read_text())["format"] == "wake-word-lab/4"


def test_reference_choice_uses_sustained_power_advantage_and_forgets_after_a_gap():
    from roomkit_assistant.wakeword.lab.compression import ALTERNATIVE, CURRENT, ReferenceChoice

    choice = ReferenceChoice()
    better = {"stereo": 0.01, "compressed": 0.001}
    equal = {"stereo": 0.1, "compressed": 0.1}
    assert choice.select(better) == CURRENT
    assert choice.select(equal) == CURRENT
    for _ in range(100):
        choice.select(better)
    assert choice.select(equal) == ALTERNATIVE
    for _ in range(100):
        choice.select(equal)
    assert choice.select(equal) == CURRENT
    for _ in range(100):
        choice.select(better)
    assert choice.select({}) == CURRENT
    assert choice.select(better) == CURRENT


@pytest.mark.parametrize("trials", [5, 6])
def test_delayed_decoding_keeps_the_full_standard_run_but_bounds_longer_runs(trials):
    from threading import Event

    plan = Condition("quiet", "far", trials, 4)
    capture_closed = Event()
    comparison = Mock(names=["raw"])
    cues = []

    def audio():
        try:
            for i in range(plan.blocks):
                yield Pair(AudioFrame(data=bytes(640), metadata={"index": i}))
        finally:
            capture_closed.set()

    def process(pair):
        # Block decoding for the entire capture. No real devices or sleeps.
        assert capture_closed.wait(5)
        index = pair.mic.metadata["index"]
        hit = (index - WARMUP) % plan.window_blocks == 0 and plan.window(index) in (1, 4)
        return Observation({"raw": 0}, frozenset({"raw"} if hit else ()), {}, False)

    def tick(index):
        if index == plan.blocks:
            assert capture_closed.is_set()
        else:
            cues.append(index)

    comparison.process.side_effect = process
    if trials == 5:
        result = measure(plan, comparison, audio(), live=True, tick=tick)
        assert result["peak_pending_ms"] == 30_000
        assert result["combinations"]["current"]["cue_to_first_ms"] == [20, None, None, 20, None]
        assert result["combinations"]["current"]["false_windows"] == 0
        assert comparison.process.call_count == plan.blocks
        assert cues == list(range(plan.blocks))
    else:
        with pytest.raises(RuntimeError, match="Decoder buffer full"):
            measure(plan, comparison, audio(), live=True, tick=tick)
    assert capture_closed.is_set()
    comparison.close.assert_called_once()
