"""Deterministic stereo playback and known speech levels for offline comparisons."""

from __future__ import annotations

from collections.abc import Generator, Sequence

import numpy as np
from roomkit.voice.audio_frame import AudioFrame

from .comparison import Pair
from .protocol import WARMUP, Condition

SCENES = ("direct", "room", "moving", "holdout")
_RATE = 16000
_BLOCK = 320


def _rms(samples: np.ndarray) -> float:
    return float(np.sqrt(np.mean(samples.astype(float) ** 2)))


def _playback(time: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    beat = time * rng.uniform(1.4, 2.3)

    def part(notes: list[int], speed: float) -> np.ndarray:
        keys = np.array(notes)[np.floor(beat * speed).astype(int) % len(notes)]
        phase = 2 * np.pi * np.cumsum(440 * 2 ** ((keys - 69) / 12)) / _RATE
        harmonics = np.sin(phase) + 0.38 * np.sin(2 * phase) + 0.19 * np.sin(3 * phase)
        return np.asarray(harmonics * np.exp(-1.4 * ((beat * speed) % 1)))

    bass = part([45, 40, 43, 38], 1) + 0.43 * part([57, 60, 59, 62], 0.5)
    drums = rng.normal(0, 1, len(time)) * (0.085 + 0.48 * np.exp(-10 * ((beat * 2) % 1)))
    left = bass + drums + 0.78 * part([60, 67, 72, 76, 64, 69, 74], 2)
    right = bass + 0.55 * np.roll(drums, 180) + 0.84 * part([67, 72, 79, 71, 74], 3)
    return np.rint(np.column_stack((left, right)) * 3700).astype("<i2")


def _room(
    scene: str, stereo: np.ndarray, time: np.ndarray, rng: np.random.Generator
) -> np.ndarray:
    def delay(channel: np.ndarray, samples: int) -> np.ndarray:
        return np.pad(channel, (samples, 0))[: len(time)]

    left = delay(stereo[:, 0], 832).astype(float)
    right = delay(stereo[:, 1], 870).astype(float)
    if scene in ("moving", "holdout"):
        left = 9200 * np.tanh(left / 9200)
        right = 8100 * np.tanh(right / 8100)
    echo = 0.64 * left + 0.42 * right + 0.16 * delay(right, 239)
    if scene != "direct":
        for channel in (left, right):
            for lag in (57, 130, 484, 837, 1017, 1203, 1490, 1797, 2200):
                gain = rng.choice([-1.0, 1.0]) * rng.uniform(0.05, 0.145)
                echo += gain * delay(channel, lag + int(rng.integers(-19, 20)))
    if scene == "moving":
        index = np.arange(len(time))
        echo = np.interp(index + 0.5 * np.sin(time * 1.3), index, echo)
    if scene == "holdout":
        # A diffuse reflection tail instead of the shifting delay used in development.
        tail = rng.normal(0, 0.004, 3200) * np.exp(-np.arange(3200) / 1400)
        echo += np.convolve(left, tail)[: len(time)]
    return np.asarray(echo * 1900 / _rms(echo) + rng.normal(0, 22, len(time)))


def room_pairs(
    plan: Condition, scene: str, voices: Sequence[np.ndarray], level_db: float, seed: int
) -> Generator[Pair, None, None]:
    """Use each example once. An empty sequence gives a music-only control."""
    if scene not in SCENES or plan.scenario != "mac":
        raise ValueError("Expected a stereo playback scene")
    if voices and len(voices) != plan.trials:
        raise ValueError("Supply one voice example per trial")
    rng = np.random.default_rng(seed)
    time = np.arange(plan.blocks * _BLOCK) / _RATE
    playback = _playback(time, rng)
    mic = _room(scene, playback, time, rng)
    for slot, voice in enumerate(voices, 1):
        if not 0 < len(voice) <= 3 * _RATE or not _rms(voice):
            raise ValueError("Use non-silent examples of at most three seconds")
        start = (WARMUP + slot * plan.window_blocks + 15) * _BLOCK
        clip = mic[start : start + len(voice)]
        clip += voice * (_rms(clip) * 10 ** (level_db / 20) / _rms(voice))
    rounded = np.rint(mic)
    if np.max(np.abs(rounded)) >= 32767:
        raise ValueError("The mix would clip. Lower the speech level.")
    for i in range(0, len(mic), _BLOCK):
        yield Pair(
            AudioFrame(rounded[i : i + _BLOCK].astype("<i2").tobytes()),
            AudioFrame(playback[i : i + _BLOCK].tobytes(), channels=2),
        )
