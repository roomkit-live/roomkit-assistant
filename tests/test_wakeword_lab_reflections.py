"""Exercise the lab room response with synthetic PCM and no audio devices."""

import json
import sys
from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest
from roomkit.voice import WakeWordDetector

from roomkit_assistant.wakeword.echo import PlaybackPath
from roomkit_assistant.wakeword.lab.__main__ import arguments
from roomkit_assistant.wakeword.lab.comparison import Comparison, Observation
from roomkit_assistant.wakeword.lab.protocol import WARMUP, Condition, Score
from roomkit_assistant.wakeword.lab.report import display, save
from roomkit_assistant.wakeword.lab.room_echo import RoomPath
from roomkit_assistant.wakeword.lab.scenes import room_pairs


def test_late_reflections_removed_without_losing_an_independent_source():
    plan = Condition("mac", "far", 1, 4)
    voice = np.random.default_rng(4).normal(0, 0.1, 16000)
    trial = RoomPath()
    current = PlaybackPath(2)
    output, baseline, original = [], [], []
    for pair in room_pairs(plan, "room", [voice], -15, 23):
        mic = pair.mic.data
        ref = pair.reference.data
        original.append(mic)
        output.append(trial.process(ref, mic))
        baseline.append(current.process(ref, mic))

    def samples(frames):
        return np.frombuffer(b"".join(frames), "<i2").astype(float)

    raw, new, old = map(samples, (original, output, baseline))
    start = (WARMUP + plan.window_blocks + 15) * 320
    music = slice(4 * 16000, start - 16000)
    assert trial.confirmed and trial.delay_ms == pytest.approx(52, abs=0.1)
    assert new[music].std() < old[music].std() * 0.25
    assert new[music].std() < raw[music].std() * 0.1
    assert np.corrcoef(new[start : start + len(voice)], voice)[0, 1] > 0.95
    trial.reset()
    assert not trial.running and not trial.confirmed
    assert trial.residual is None and trial.delay_ms is None


def test_no_echo_with_identical_speakers_and_unrelated_microphone():
    rng = np.random.default_rng(72)
    trial = RoomPath()
    with np.errstate(all="raise"):
        for _ in range(140):
            mono = rng.integers(-2000, 2000, 320, dtype="<i2")
            mic = rng.integers(-2000, 2000, 320, dtype="<i2").tobytes()
            assert trial.process(np.repeat(mono, 2).tobytes(), mic) == mic
    assert not trial.confirmed
    assert trial.process(bytes(640), mic) is None
    assert not trial.running
    assert trial.process(bytes(1280), mic) is None


def test_same_reference_and_independent_decoders_across_a_gap():
    detector = Mock(spec=WakeWordDetector)
    detector.process.return_value = None
    comparison = Comparison(detector, None, True, compare_reflections=True)
    try:
        frames = room_pairs(Condition("mac", "far", 1, 4), "direct", [], -6, 41)
        for _ in range(100):
            pair = next(frames)
            obs = comparison.process(pair)
        assert {"stereo", "reflections", "residual", "reflections_residual"} <= obs.power.keys()
        assert "mono" not in obs.power
        assert all(call.args[0].channels == 1 for call in detector.process.call_args_list)
        detector.reset.reset_mock()
        gap = comparison.process(replace(pair, discontinuity=True))
        assert set(gap.power) == {"raw", "reference", "side"}
        assert {call.args[0] for call in detector.reset.call_args_list} == {
            "stereo",
            "residual",
            "reflections",
            "reflections_residual",
        }
        assert not comparison.process(next(frames)).delays_ms
    finally:
        comparison.close()


def test_counts_reflections_independently_and_keeps_raw_hits_shared(tmp_path, capsys):
    plan = Condition("mac", "far", 3, 4)
    score = Score(
        plan, ["raw", "stereo", "reflections", "reflections+noise", "reflections_residual"]
    )
    events = {
        0: ["reflections"],
        1: ["raw"],
        2: ["stereo"],
        3: ["reflections+noise", "reflections_residual"],
    }
    for i in range(plan.blocks):
        matches = events.get(plan.window(i), ()) if plan.cue(i) else ()
        score.add(Observation({"raw": 0.01, "reference": 0.02}, frozenset(matches), {}, False))
    result = score.report()
    scores = result["combinations"]
    assert scores["current"]["cue_to_first_ms"] == [20, 20, None]
    assert scores["room_listener"]["cue_to_first_ms"] == [20, None, 20]
    assert scores["room_listener"]["false_windows"] == 1
    assert scores["current"]["false_windows"] == 0
    display(result)
    assert "Only room_listener" in capsys.readouterr().out
    dest = tmp_path / "test.json"
    save(dest, [result], simulated=True, denoise="dpdfnet", sensitivity="balanced")
    assert json.loads(dest.read_text())["format"] == "wake-word-lab/7"


def test_voices_never_enter_playback_and_are_mixed_at_requested_level():
    plan = Condition("mac", "far", 1, 4)
    voice = np.sin(np.arange(16000) * 0.3)
    control = room_pairs(plan, "moving", [], -15, 41)
    trial = room_pairs(plan, "moving", [voice], -15, 41)
    music, mixture = [], []
    for clean, mixed in zip(control, trial, strict=True):
        assert clean.reference == mixed.reference
        music.append(clean.mic.data)
        mixture.append(mixed.mic.data)
    start = (WARMUP + plan.window_blocks + 15) * 320
    ref = np.frombuffer(b"".join(music), "<i2").astype(float)
    delta = np.frombuffer(b"".join(mixture), "<i2") - ref
    assert not delta[:start].any() and not delta[start + len(voice) :].any()
    segment = slice(start, start + len(voice))
    ratio = np.linalg.norm(delta[segment]) / np.linalg.norm(ref[segment])
    assert 20 * np.log10(ratio) == pytest.approx(-15, abs=0.01)


@pytest.mark.parametrize("other", ["--compare-compression", "--compare-webrtc"])
def test_reflection_comparison_cannot_stack_experiments(monkeypatch, other):
    monkeypatch.setattr(sys, "argv", ["lab", "--compare-reflections", other])
    with pytest.raises(SystemExit, match="2"):
        arguments()


def test_control_benchmark_labels_false_wakes_and_omits_private_inputs(
    tmp_path, monkeypatch, capsys
):
    from roomkit_assistant.wakeword.lab import benchmark

    detector = Mock(spec=WakeWordDetector)
    detector.process.return_value = None
    denoiser = Mock()
    denoiser.process.side_effect = lambda frame, name: frame
    monkeypatch.setattr(benchmark, "not_ready_reason", lambda phrase: None)
    monkeypatch.setattr(benchmark, "read_phrase", lambda path: np.ones(1000))
    monkeypatch.setattr(benchmark, "load_detector", lambda *args: detector)
    monkeypatch.setattr(benchmark, "build_denoiser", lambda *args: denoiser)
    dest = tmp_path / "measurements.json"
    args = "benchmark --phrase private-phrase --controls private.wav --scenes direct --levels -6"
    monkeypatch.setattr(sys, "argv", [*args.split(), "--output", str(dest)])
    benchmark.main()
    assert "Every detection is a false wake" in capsys.readouterr().out
    report = dest.read_text()
    assert "private" not in report
    (row,) = json.loads(report)["conditions"]
    assert (row["case"], row["trials"], row["speech_db"]) == ("control", 1, -6)
    assert row["combinations"]["room_listener"]["hits"] == 0
    denoiser.close.assert_called_once()
    detector.close.assert_called_once()
