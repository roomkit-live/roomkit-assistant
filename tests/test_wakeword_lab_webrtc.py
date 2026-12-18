"""Device-free checks for the WebRTC wake word comparison."""

import json
import sys
from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest
from roomkit.voice.audio_frame import AudioFrame
from roomkit.voice.pipeline.aec import WebRTCAECProvider

from roomkit_assistant.wakeword.lab import webrtc
from roomkit_assistant.wakeword.lab.__main__ import arguments
from roomkit_assistant.wakeword.lab.comparison import Comparison, Observation, Pair
from roomkit_assistant.wakeword.lab.protocol import BLOCK_MS, PROMPT_MS, WARMUP, Condition, Score
from roomkit_assistant.wakeword.lab.report import display, save
from roomkit_assistant.wakeword.lab.sources import simulate


@pytest.fixture
def providers(monkeypatch):
    aec = Mock(spec=WebRTCAECProvider)
    gain = Mock(spec=WebRTCAECProvider)

    def build(sample_rate, *, enable_agc=False):
        assert sample_rate == 16000
        return gain if enable_agc else aec

    monkeypatch.setattr(webrtc, "WebRTCAECProvider", build)
    return aec, gain


@pytest.mark.parametrize("missing", [False, True])
def test_reference_precedes_capture_and_gaps_reset_all_decoders(providers, missing):
    provider, gain = providers
    detector = Mock()
    detector.process.return_value = None
    denoiser = Mock()
    denoiser.process.side_effect = lambda frame, key: replace(frame, data=bytes(640))
    mic = AudioFrame(data=b"\x05\x00" * 320)
    stereo = np.tile(np.array([32000, 24000], dtype="<i2"), 320)
    pair = Pair(mic, AudioFrame(data=stereo.tobytes(), channels=2))
    clean = replace(mic, data=b"\x01\x00" * 320, metadata={"echo_cancelled": True})
    provider.process.return_value = clean
    boosted = replace(clean, data=b"\x03\x00" * 320, metadata={"automatic_gain_control": True})
    gain.process.return_value = boosted
    comparison = Comparison(detector, denoiser, True, compare_webrtc=True)
    try:
        comparison.process(pair)
        activate, feed, process = provider.method_calls
        assert [activate[0], feed[0], process[0]] == [
            "set_stream_active",
            "feed_reference",
            "process",
        ]
        reference, key = feed.args
        assert activate.args == (key, True)
        assert (reference.sample_rate, reference.channels) == (16000, 1)
        assert reference.data == np.full(320, 28000, dtype="<i2").tobytes()
        assert process.args[0].data == mic.data and process.args[1] == key
        gain.set_stream_active.assert_called_once_with(key, False)
        gain.feed_reference.assert_not_called()
        gain.process.assert_called_once_with(clean, key)
        denoiser.process.assert_any_call(boosted, "webrtc_agc")
        inputs = {name: frame.data for (frame, name), _ in detector.process.call_args_list}
        assert inputs["webrtc"] == clean.data
        assert inputs["webrtc+noise"] == bytes(640)
        assert inputs["webrtc_agc"] == boosted.data
        assert inputs["webrtc_agc+noise"] == bytes(640)
        assert reference.data not in inputs.values()
        assert "mono" not in comparison.names and "residual+noise" not in comparison.names

        comparison.reset_decoders()
        provider.reset.assert_not_called()
        gain.reset.assert_not_called()
        detector.reset.reset_mock()
        gap = Pair(mic) if missing else replace(pair, discontinuity=True)
        assert "webrtc" not in comparison.process(gap).power
        provider.reset.assert_called_once_with(key)
        gain.reset.assert_called_once_with(key)
        detector.reset.assert_any_call("webrtc_agc")
        detector.reset.assert_any_call("webrtc_agc+noise")
        denoiser.reset.assert_any_call("webrtc_agc")
        detector.reset.assert_any_call("webrtc")
        detector.reset.assert_any_call("webrtc+noise")
        denoiser.reset.assert_any_call("webrtc")
        comparison.process(pair)
        assert provider.set_stream_active.call_count == 2
    finally:
        comparison.close()
    provider.close.assert_called_once()
    gain.close.assert_called_once()


@pytest.mark.parametrize("bypass", ["aec", "gain"])
def test_bypass_cannot_credit_a_raw_match_to_webrtc(providers, bypass):
    provider, gain = providers
    comparison = Comparison(Mock(), None, True, compare_webrtc=True)
    pair = Pair(AudioFrame(data=bytes(640)), AudioFrame(data=bytes(1280), channels=2))
    clean = replace(pair.mic, metadata={"echo_cancelled": True})
    provider.process.return_value = pair.mic if bypass == "aec" else clean
    gain.process.return_value = clean
    try:
        assert "webrtc+noise" not in comparison.names
        assert "webrtc_agc+noise" not in comparison.names
        with pytest.raises(RuntimeError, match="bypassed"):
            comparison.process(pair)
    finally:
        comparison.close()


def test_webrtc_listener_shares_raw_matches_and_counts_only_its_own_filters(tmp_path, capsys):
    plan = Condition("mac", "far", 3, 4)
    score = Score(plan, ["raw", "raw+noise", "stereo", "residual", "webrtc", "webrtc+noise"])
    hits = {0: ["webrtc"], 1: ["raw+noise"], 2: ["residual"], 3: ["webrtc+noise", "webrtc"]}
    for i in range(plan.blocks):
        match = hits.get(plan.window(i), []) if (i - WARMUP) % plan.window_blocks == 0 else []
        score.add(Observation({"raw": 0.01, "reference": 0.02}, frozenset(match), {}, False))
    result = score.report()
    scores = result["combinations"]
    assert scores["current"]["cue_to_first_ms"] == [20, 20, None]
    assert scores["current"]["false_windows"] == 0
    assert scores["webrtc_listener"]["cue_to_first_ms"] == [20, None, 20]
    assert scores["webrtc_listener"]["false_windows"] == 1
    assert scores["all_paths"]["hits"] == 3
    display(result)
    assert "Only webrtc_listener" in capsys.readouterr().out
    dest = tmp_path / "comparison.json"
    save(dest, [result], simulated=True, denoise="dpdfnet", sensitivity="balanced")
    assert json.loads(dest.read_text())["format"] == "wake-word-lab/5"


def test_gain_scores_are_independent_and_show_playback_during_green_prompts(tmp_path, capsys):
    plan = Condition("mac", "far", 3, 4)
    score = Score(plan, ["raw", "webrtc", "webrtc+noise", "webrtc_agc", "webrtc_agc+noise"])
    hits = {0: ["webrtc_agc"], 1: ["raw"], 2: ["webrtc"], 3: ["webrtc_agc+noise"]}
    for i in range(plan.blocks):
        slot = plan.window(i)
        offset = (i - WARMUP) % plan.window_blocks
        match = hits.get(slot, []) if offset == 0 else []
        active = slot != 2 or offset * BLOCK_MS >= 1000
        power = {"raw": 0.01, "reference": 0.01 if active else 0.0}
        score.add(Observation(power, frozenset(match), {}, False))
    result = score.report()
    scores = result["combinations"]
    assert scores["webrtc_listener"]["cue_to_first_ms"] == [20, 20, None]
    assert scores["agc_listener"]["cue_to_first_ms"] == [20, None, 20]
    assert scores["agc_listener"]["false_windows"] == 1
    assert scores["current"]["hits"] == 1
    assert result["prompt_playback_ms"] == [PROMPT_MS, PROMPT_MS - 1000, PROMPT_MS]
    display(result)
    assert "1 added, 1 lost" in capsys.readouterr().out
    dest = tmp_path / "gain.json"
    save(dest, [result], simulated=True, denoise="dpdfnet", sensitivity="balanced")
    assert json.loads(dest.read_text())["format"] == "wake-word-lab/6"


@pytest.mark.parametrize("extra", [["--scenario", "quiet"], ["--compare-compression"]])
def test_webrtc_requires_one_mac_comparison(monkeypatch, extra):
    monkeypatch.setattr(sys, "argv", ["lab", "--compare-webrtc", *extra])
    with pytest.raises(SystemExit, match="2"):
        arguments()


def test_real_webrtc_reduces_simulated_playback_without_changing_current_filter():
    try:
        experiment = Comparison(Mock(), None, True, compare_webrtc=True)
    except (ImportError, OSError) as exc:
        pytest.skip(f"Native WebRTC unavailable: {exc}")
    baseline = Comparison(Mock(), None, True)
    experiment.detector.process.return_value = baseline.detector.process.return_value = None
    plan = Condition("mac", "far", 1, 4)
    raw = reduced = 0.0
    try:
        for i, pair in enumerate(simulate(plan, np.zeros(1))):
            current = baseline.process(pair)
            measured = experiment.process(pair)
            for name in ("stereo", "residual", "raw"):
                assert current.power.get(name) == measured.power.get(name)
            if i >= WARMUP:
                raw += measured.power["raw"]
                reduced += measured.power["webrtc"]
            if i == WARMUP + plan.window_blocks - 1:
                break
        assert reduced < raw * 0.5
    finally:
        experiment.close()
        baseline.close()
