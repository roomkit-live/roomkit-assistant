"""Run independent recognition streams on the local wake worker."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from roomkit.voice import WakeWordDetection, WakeWordDetector
from roomkit.voice.pipeline.resampler import SincResamplerProvider

from roomkit_assistant.wakeword.playback import RESIDUAL_DELAY_MS, PlaybackReference

if TYPE_CHECKING:
    from roomkit.voice.audio_frame import AudioFrame
    from roomkit.voice.pipeline.denoiser.base import DenoiserProvider

logger = logging.getLogger(__name__)

# Kroko and the bundled DPDFNet model both expect 16 kHz. Live can capture
# at 24 kHz, which DPDFNet would otherwise pass through unchanged.
_RATE = 16000


def with_noise_suppression(
    detector: WakeWordDetector, mode: str, *, cancel_playback: bool = False
) -> EnhancedDetector:
    """Prepare the wake model's input, with optional noise and playback filters."""
    denoiser = None
    if mode != "none":
        from roomkit_assistant.engine_audio import build_denoiser

        try:
            denoiser = build_denoiser(mode, _RATE)
        except Exception:
            logger.warning("Could not prepare wake word noise suppression", exc_info=True)
    # DPDFNet's streaming output trails the microphone by 50 ms.
    delay_ms = 50 if mode == "dpdfnet" else 0
    logger.debug(
        "Wake word filters: denoiser=%s playback=%s", mode if denoiser else "none", cancel_playback
    )
    return EnhancedDetector(detector, denoiser, delay_ms, cancel_playback=cancel_playback)


class EnhancedDetector(WakeWordDetector):
    """Share recognizer weights, with independent decoding state for each signal."""

    def __init__(
        self,
        detector: WakeWordDetector,
        denoiser: DenoiserProvider | None,
        delay_ms: int,
        *,
        cancel_playback: bool = False,
    ) -> None:
        self._detector = detector
        self._denoiser = denoiser
        self._resampler = SincResamplerProvider()
        self._delay_ms = delay_ms
        self._failed_resampling: set[str] = set()
        self._failed_denoising: set[str] = set()
        self._failed_residual: set[str] = set()
        self._cancel_playback = cancel_playback
        self._references: dict[str, PlaybackReference | None] = {}
        self._playing: set[str] = set()
        self._replay: dict[float, bytes] = {}

    def take_replay(self) -> dict[float, bytes]:
        """Take the matched microphone audio once, after the worker resets."""
        audio, self._replay = self._replay, {}
        return audio

    @property
    def name(self) -> str:
        return self._detector.name

    def process(self, frame: AudioFrame, stream: str) -> WakeWordDetection | None:
        if stream in self._failed_resampling:
            return self._detector.process(frame, stream)
        # Convert once on the wake worker. Both of Kroko's staggered decoders
        # and the optional filters use 16 kHz. The session keeps its own rate.
        try:
            converted = self._resampler.resample(frame, _RATE, 1, 2, stream)
        except Exception:
            self._failed_resampling.add(stream)
            self._stop_playback(stream)
            # Sherpa requires a constant sample rate for the life of a stream.
            self._detector.reset(stream)
            logger.warning("Wake word continuing on the original microphone", exc_info=True)
            return self._detector.process(frame, stream)
        # Noise suppression can remove quiet syllables. Try unfiltered speech first.
        raw = self._detector.process(converted, stream)
        if raw is not None:
            return raw
        if self._cancel_playback and (
            match := self._without_playback(converted, stream, frame.sample_rate)
        ):
            return match
        return self._noise_suppressed(converted, stream)

    def _noise_suppressed(
        self, frame: AudioFrame, stream: str, reference: PlaybackReference | None = None
    ) -> WakeWordDetection | None:
        """Denoise each input with independent streaming state and decoder history."""
        if self._denoiser is None or stream in self._failed_denoising:
            return None
        try:
            clean = self._denoiser.process(frame, stream)
            if reference is not None:
                reference.remember_denoised(clean)
            match = self._detector.process(clean, f"{stream}:clean")
            if match is not None:
                if reference is None:
                    logger.info("Wake word matched on noise-suppressed audio")
                else:
                    logger.info(
                        "Wake word matched after playback cancellation and noise suppression"
                    )
                return replace(match, elapsed_ms=match.elapsed_ms + self._delay_ms)
        except Exception:
            self._failed_denoising.add(stream)
            logger.warning("Wake word continuing without noise suppression", exc_info=True)
        return None

    def _without_playback(
        self, frame: AudioFrame, stream: str, source_rate: int
    ) -> WakeWordDetection | None:
        key = f"{stream}:playback"
        try:
            if stream not in self._references:
                self._references[stream] = PlaybackReference()
            reference = self._references[stream]
            if reference is None:
                return None
            mic = reference.process(frame)
            if mic is None:
                self._reset_playback_filters(stream)
                return None
            self._playing.add(stream)
            match = self._detector.process(mic, key)
            replay_delay = None
            residual = False
            if match is not None:
                logger.info("Wake word matched after playback cancellation")
            elif reference.echo_detected:
                match = self._noise_suppressed(mic, key, reference)
                if match is not None:
                    replay_delay = self._delay_ms
                elif stream not in self._failed_residual and (extra := reference.residual_frame):
                    try:
                        match = self._detector.process(extra, f"{key}:residual")
                    except Exception:
                        self._failed_residual.add(stream)
                        logger.warning("Residual wake decoder unavailable", exc_info=True)
                    if match is not None:
                        residual = True
                        replay_delay = RESIDUAL_DELAY_MS
                        match = replace(match, elapsed_ms=match.elapsed_ms + RESIDUAL_DELAY_MS)
                        logger.info("Wake word matched after residual echo suppression")
            if match is not None:
                # Convert only on a hit, on the wake worker. A failed replay
                # must never cost the match or prevent the original replay.
                try:
                    self._replay = {
                        block.metadata["captured_at"]: self._resampler.resample(
                            block, source_rate, 1, 2, stream
                        ).data
                        for block in reference.replay(replay_delay, residual=residual)
                    }
                except Exception:
                    self._replay = {}
                    logger.warning("Replaying original wake microphone", exc_info=True)
                return replace(match, elapsed_ms=match.elapsed_ms + reference.delay_ms)
        except Exception:
            self._stop_playback(stream)
            self._references[stream] = None
            logger.warning("Wake word continuing without playback cancellation", exc_info=True)
        return None

    def _stop_playback(self, stream: str) -> None:
        reference = self._references.pop(stream, None)
        if reference is not None:
            reference.close()
        self._reset_playback_filters(stream)

    def _reset_playback_filters(self, stream: str) -> None:
        if stream in self._playing:
            self._playing.remove(stream)
            key = f"{stream}:playback"
            self._detector.reset(key)
            self._detector.reset(f"{key}:clean")
            self._detector.reset(f"{key}:residual")
            self._failed_residual.discard(stream)
            self._failed_denoising.discard(key)
            if self._denoiser is not None:
                self._denoiser.reset(key)

    def reset(self, stream: str) -> None:
        self._stop_playback(stream)
        self._failed_resampling.discard(stream)
        self._failed_denoising.discard(stream)
        self._detector.reset(stream)
        self._detector.reset(f"{stream}:clean")
        self._resampler.reset(stream)
        if self._denoiser is not None:
            self._denoiser.reset(stream)

    def close(self) -> None:
        self._replay.clear()
        for stream in list(self._references):
            self._stop_playback(stream)
        self._detector.close()
        self._resampler.close()
        if self._denoiser is not None:
            self._denoiser.close()
