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
from .room_echo import RoomPath
from .webrtc import WebRTCPath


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


def _references(
    ref: AudioFrame | None, powers: dict[str, float], *, compress: bool
) -> dict[str, bytes]:
    if ref is None:
        return {}
    if (ref.sample_rate, ref.channels, ref.sample_width, len(ref.data)) != (16000, 2, 2, 1280):
        raise ValueError("Expected 20 ms of 16 kHz stereo PCM16 playback")
    powers["reference"] = _power(ref.data)
    # Sum in a wider type so loud samples cannot wrap around.
    stereo = np.frombuffer(ref.data, "<i2").reshape(-1, 2).astype(float)
    side = (stereo[:, 0] - stereo[:, 1]) / 65536.0
    powers["side"] = float(side @ side) / len(side)
    if compress:
        return {"stereo": ref.data, "compressed": compressed_reference(stereo)}
    return {"stereo": ref.data, "mono": stereo.mean(axis=1).astype("<i2").tobytes()}


class Comparison:
    """Share model weights and keep the decoder and filter states separate."""

    def __init__(
        self,
        detector: WakeWordDetector,
        denoiser: DenoiserProvider | None,
        mac: bool,
        *,
        compare_compression: bool = False,
        compare_webrtc: bool = False,
        compare_reflections: bool = False,
    ):
        experiments = sum((compare_compression, compare_webrtc, compare_reflections))
        if experiments > 1:
            raise ValueError("Choose one playback comparison per run")
        self.detector = detector
        self.denoiser = denoiser
        self._webrtc = WebRTCPath() if mac and compare_webrtc else None
        self._resampler = SincResamplerProvider()
        self._filters: dict[str, PlaybackPath | RoomPath] = {}
        self._residuals: dict[str, str] = {}
        if mac:
            # Each experiment replaces the mono baseline and extra residual denoising.
            if compare_compression:
                self._filters["compressed"] = PlaybackPath(2)
                self._residuals["compressed"] = "compressed_residual"
            elif compare_reflections:
                self._filters["reflections"] = RoomPath()
                self._residuals["reflections"] = "reflections_residual"
            elif not self._webrtc:
                self._filters["mono"] = PlaybackPath(1)
            self._filters["stereo"] = PlaybackPath(2)
            self._residuals["stereo"] = "residual"
        self._denoised = ["raw", *self._filters]
        if self._webrtc:
            self._denoised.extend(("webrtc", "webrtc_agc"))
        self.names = [*self._denoised, *self._residuals.values()]
        if not experiments:
            self._denoised.extend(self._residuals.values())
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
        if self._webrtc:
            self._webrtc.reset()
        if self.denoiser:
            for name in self._denoised:
                self.denoiser.reset(name)

    def process(self, pair: Pair) -> Observation:
        powers: dict[str, float] = {}
        matches: set[str] = set()
        delays: dict[str, float] = {}

        def detect(frame: AudioFrame, name: str) -> None:
            powers[name] = _power(frame.data)
            if self.detector.process(frame, name) is not None:
                matches.add(name)
                self.detector.reset(name)

        def check(frame: AudioFrame, name: str, *, denoise: bool = True) -> None:
            detect(frame, name)
            if self.denoiser and denoise and name in self._denoised:
                detect(self.denoiser.process(frame, name), name + "+noise")

        raw = self._resampler.resample(pair.mic, 16000, 1, 2, "mic")
        check(raw, "raw")
        if self._filters:
            references = _references(
                pair.reference, powers, compress="compressed" in self._filters
            )
            if self._webrtc:
                if references and not pair.discontinuity:
                    cancelled, amplified = self._webrtc.process(references["mono"], raw)
                    check(cancelled, "webrtc")
                    check(amplified, "webrtc_agc")
                elif self._webrtc.running:
                    self._webrtc.reset()
                    self._reset_filter("webrtc")
                    self._reset_filter("webrtc_agc")
            for name, path in self._filters.items():
                residual = self._residuals.get(name)
                running = path.running
                data = None
                if references and not (pair.discontinuity and running):
                    source = "stereo" if name == "reflections" else name
                    data = path.process(references[source], raw.data)
                if data is None:
                    if running:
                        path.reset()
                        self._reset_filter(name)
                        if residual:
                            self._reset_filter(residual)
                    continue
                check(replace(raw, data=data), name, denoise=path.confirmed)
                if residual and path.residual is not None:
                    check(replace(raw, data=path.residual), residual)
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
        if self._webrtc:
            self._webrtc.close()
        self._resampler.close()
