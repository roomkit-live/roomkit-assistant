"""Local input sources. A single tap serves both playback cancellation candidates."""

from __future__ import annotations

import queue
import time
import wave
from collections import deque
from collections.abc import Generator
from contextlib import ExitStack
from pathlib import Path
from threading import Event

import numpy as np
from roomkit.voice.audio_frame import AudioFrame
from roomkit.voice.capture import LocalMicSource

from roomkit_assistant.wakeword.playback import DELAY_MS, SystemPlayback

from .comparison import Pair
from .protocol import BLOCK_MS, WARMUP, Condition


def capture(condition: Condition, device: int | None) -> Generator[Pair, None, None]:
    """Keep DSP off the capture thread and reject runs that lose real-time pacing."""
    frames: queue.Queue[AudioFrame] = queue.Queue(maxsize=30)
    overrun = Event()

    def receive(frame: AudioFrame) -> None:
        try:
            frames.put_nowait(frame)
        except queue.Full:
            overrun.set()

    with ExitStack() as resources:
        tap = None
        if condition.scenario == "mac":
            tap = SystemPlayback(channels=2)
            resources.callback(tap.close)
        mic = LocalMicSource(sample_rate=24000, input_device=device, backlog_seconds=0.25)
        resources.callback(mic.close)
        resources.callback(mic.subscribe(receive).unsubscribe)
        mic.start()
        pending: deque[AudioFrame] = deque()
        wait = DELAY_MS // BLOCK_MS if tap else 0
        for _ in range(condition.blocks + wait):
            try:
                pending.append(frames.get(timeout=2))
            except queue.Empty as exc:
                raise RuntimeError(
                    "No microphone input. Check the device and permission."
                ) from exc
            if len(pending) <= wait:
                continue
            frame = pending.popleft()
            stamp = frame.metadata.get("captured_at")
            if overrun.is_set() or (stamp is not None and time.monotonic() - stamp > 0.6):
                raise RuntimeError("Audio processing fell behind. Close busy apps and retry.")
            if tap is None:
                yield Pair(frame)
                continue
            if stamp is None:
                raise RuntimeError("The microphone has no monotonic timestamps.")
            ns = round(stamp * 1e9)
            block = tap.read(ns)
            if block is None:
                yield Pair(frame)
            else:
                yield Pair(
                    frame,
                    AudioFrame(data=block.data, sample_rate=16000, channels=2),
                    (block.timestamp_ns - ns) / 1e6,
                    tap.discontinuity,
                )


def read_phrase(path: Path) -> np.ndarray:
    """Read one short, explicitly supplied PCM example for a hardware-free run."""
    with wave.open(str(path), "rb") as wav:
        rate = wav.getframerate()
        count = wav.getnframes()
        if (
            wav.getnchannels() != 1
            or wav.getsampwidth() != 2
            or not 8000 <= rate <= 48000
            or not 0 < count <= 3 * rate
        ):
            raise ValueError("Use one mono PCM16 WAV, 8–48 kHz, up to 3 seconds.")
        samples = np.frombuffer(wav.readframes(count), "<i2").astype(float)
    if len(samples) != count or not samples.any():
        raise ValueError("The example is truncated or silent.")
    signal = np.interp(np.arange(0, count, rate / 16000), np.arange(count), samples)
    return np.asarray(signal / np.max(np.abs(signal)))


def simulate(
    condition: Condition, phrase: np.ndarray, *, compress_speakers: bool = False
) -> Generator[Pair, None, None]:
    """A repeatable two-speaker path for comparing algorithms without devices."""
    rng = np.random.default_rng(82)
    # Vary the music between windows while keeping the same bed for near and far.
    history = np.zeros((1440, 2))
    gain = 11000 if condition.distance == "near" else 3500
    for index in range(condition.blocks):
        t = (np.arange(320) + index * 320) / 16000
        chord = (index // 40) % 4
        melody = np.sin(2 * np.pi * t[:, None] * np.array([220, 330]) * (1 + chord / 4))
        backing = np.sin(2 * np.pi * 110 * t[:, None])
        music = 4100 * melody + 2100 * backing + rng.normal(0, 1300, (320, 2))
        history[:-320] = history[320:]
        if compress_speakers:
            # The tap sees the original playback. Use different saturation curves
            # for the two simulated speakers and the candidate's reference.
            music = np.clip(3 * music, -32768, 32767)
            limits = np.array([7400, 8900])
            history[-320:] = limits * np.arctan(music / limits)
        else:
            history[-320:] = music
        mic = rng.normal(0, 30, 320)
        if condition.scenario != "quiet":
            # Different direct paths and an early reflection.
            mic += 0.65 * history[288:608, 0] + 0.48 * history[248:568, 1]
            mic += 0.17 * history[32:352, 0]
        if 1 <= condition.window(index) <= condition.trials:
            start = ((index - WARMUP) % condition.window_blocks - 15) * 320
            if 0 <= start < len(phrase):
                word = phrase[start : start + 320]
                mic[: len(word)] += word * gain
        yield Pair(
            AudioFrame(data=np.clip(mic, -32768, 32767).astype("<i2").tobytes()),
            AudioFrame(data=music.astype("<i2").tobytes(), channels=2)
            if condition.scenario == "mac"
            else None,
        )
