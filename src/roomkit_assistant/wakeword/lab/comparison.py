"""Compare independent RoomKit decoders on the same live or synthetic input."""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
from roomkit.voice import WakeWordDetector
from roomkit.voice.audio_frame import AudioFrame
from roomkit.voice.pipeline.denoiser.base import DenoiserProvider
from roomkit.voice.pipeline.resampler import SincResamplerProvider

from roomkit_assistant.wakeword.echo import PlaybackPath

from .compression import compressed_reference


@dataclass(frozen=True)
class Pair:
    mic: AudioFrame
    reference: AudioFrame | None = None
    skew_ms: float = 0.0
    discontinuity: bool = False


@dataclass(frozen=True)
class Observation:
    """Only aggregate power, timing and matches may reach the scoring code."""

    power: dict[str, float]
    matches: frozenset[str]
    delays_ms: dict[str, float]
    clipped: bool


def _power(data: bytes) -> float:
    samples = np.frombuffer(data, "<i2").astype(float) / 32768.0
    return float(samples @ samples) / len(samples)


class Comparison:
    """Share model weights and keep the decoder and filter states separate."""

    def __init__(
        self,
        detector: WakeWordDetector,
        denoiser: DenoiserProvider | None,
        mac: bool,
        *,
        compare_compression: bool = False,
    ):
        self.detector = detector
        self.denoiser = denoiser
        self._resampler = SincResamplerProvider()
        self._filters: dict[str, PlaybackPath] = {}
        self._residuals: dict[str, str] = {}
        if mac:
            # Reuse the mono baseline's budget. Both stereo paths get independent
            # filters and decoders but exactly the same capture and playback timing.
            if compare_compression:
                self._filters["compressed"] = PlaybackPath(2)
                self._residuals["compressed"] = "compressed_residual"
            else:
                self._filters["mono"] = PlaybackPath(1)
            self._filters["stereo"] = PlaybackPath(2)
            self._residuals["stereo"] = "residual"
        self.names = ["raw", *self._filters, *self._residuals.values()]
        self._denoised = ["raw", *self._filters] if compare_compression else self.names.copy()
        if denoiser:
            self.names.extend(name + "+noise" for name in self._denoised)

    def reset_decoders(self) -> None:
        # Start each timed attempt with fresh words, keeping the learned room response.
        for name in self.names:
            self.detector.reset(name)

    def reset(self) -> None:
        self.reset_decoders()
        self._resampler.reset("mic")
        for path in self._filters.values():
            path.reset()
        if self.denoiser:
            for name in self._denoised:
                self.denoiser.reset(name)

    def process(self, pair: Pair) -> Observation:
        powers: dict[str, float] = {}
        matches: set[str] = set()
        delays: dict[str, float] = {}

        def check(frame: AudioFrame, name: str) -> None:
            powers[name] = _power(frame.data)
            if self.detector.process(frame, name) is not None:
                matches.add(name)
                self.detector.reset(name)

        raw = self._resampler.resample(pair.mic, 16000, 1, 2, "mic")
        check(raw, "raw")
        if self.denoiser:
            check(self.denoiser.process(raw, "raw"), "raw+noise")
        if self._filters:
            ref = pair.reference
            if ref is not None:
                if (ref.sample_rate, ref.channels, ref.sample_width, len(ref.data)) != (
                    16000,
                    2,
                    2,
                    1280,
                ):
                    raise ValueError("Expected 20 ms of 16 kHz stereo PCM16 playback")
                powers["reference"] = _power(ref.data)
                # Sum in a wider type so loud samples cannot wrap around.
                stereo = np.frombuffer(ref.data, "<i2").reshape(-1, 2).astype(float)
                side = (stereo[:, 0] - stereo[:, 1]) / 65536.0
                powers["side"] = float(side @ side) / len(side)
                references = {"stereo": ref.data}
                if "compressed" in self._filters:
                    references["compressed"] = compressed_reference(stereo)
                else:
                    references["mono"] = stereo.mean(axis=1).astype("<i2").tobytes()
            for name, path in self._filters.items():
                residual = self._residuals.get(name)
                running = path.running
                data = None
                if ref is not None and not (pair.discontinuity and running):
                    data = path.process(references[name], raw.data)
                if data is None:
                    if running:
                        path.reset()
                        self._reset_filter(name)
                        if residual:
                            self._reset_filter(residual)
                    continue
                mic = replace(raw, data=data)
                check(mic, name)
                if self.denoiser and path.confirmed:
                    check(self.denoiser.process(mic, name), name + "+noise")
                if residual and path.residual is not None:
                    reduced = replace(raw, data=path.residual)
                    check(reduced, residual)
                    if self.denoiser and residual in self._denoised:
                        check(self.denoiser.process(reduced, residual), residual + "+noise")
                if path.delay_ms is not None:
                    delays[name] = path.delay_ms - pair.skew_ms
        pcm = np.frombuffer(pair.mic.data, "<i2")
        clipped = bool(np.any((pcm == 32767) | (pcm == -32768)))
        return Observation(powers, frozenset(matches), delays, clipped)

    def _reset_filter(self, name: str) -> None:
        self.detector.reset(name)
        if self.denoiser and name in self._denoised:
            self.denoiser.reset(name)
            self.detector.reset(name + "+noise")

    def close(self) -> None:
        self.reset()
        self._resampler.close()
