"""Pair the Mac's playback with the microphone on an audio worker."""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import replace
from typing import TYPE_CHECKING

from roomkit.voice import AudioFrame, pipeline
from roomkit.voice.pipeline.resampler import SincResamplerProvider

if TYPE_CHECKING:
    from roomkit_assistant.wakeword.playback import SystemPlayback

logger = logging.getLogger(__name__)

BLOCK_MS = 20
TAP_WAIT_MS = 60
FILTER_DELAY_MS = 60  # RoomKit's 16 kHz playback profile, RFC §12.3.2
TOTAL_DELAY_MS = TAP_WAIT_MS + FILTER_DELAY_MS
_WAIT = TAP_WAIT_MS // BLOCK_MS
_DELAY = FILTER_DELAY_MS // BLOCK_MS


def supported() -> bool:
    """Keep a checkout runnable against the released SDK while the new API ships."""
    return hasattr(pipeline, "PlaybackDenoiserProvider") and hasattr(
        pipeline, "DenoisedVADProvider"
    )


class PlaybackFilter:
    """One capture timeline. The tap never leaves this worker's processing path."""

    def __init__(self, tap: SystemPlayback, stream: str) -> None:
        self._tap = tap
        self._stream = stream
        self._resampler = SincResamplerProvider()
        self._pending: deque[AudioFrame] = deque()
        self._dry: deque[bytes] = deque()
        self._failed = False
        self._closed = False
        self._tail = 0
        self._provider = pipeline.PlaybackDenoiserProvider(self._reference)

    @property
    def active(self) -> bool:
        """Keep the extra wake decoders for a short tail after a confirmed echo."""
        return self._tail > 0

    def _reference(self, frame: AudioFrame, stream: str) -> AudioFrame | None:
        stamp = frame.metadata.get("captured_at")
        if stamp is None or frame.metadata.get("replayed") or self._failed:
            return None
        try:
            block = self._tap.read(round(stamp * 1e9))
        except Exception:
            self._disable()
            return None
        if block is None or self._tap.discontinuity:
            return None
        if (block.sample_rate, block.channels, block.sample_width, len(block.data)) != (
            16000,
            2,
            2,
            1280,
        ):
            return None
        return AudioFrame(data=block.data, sample_rate=16000, channels=2)

    def _disable(self) -> None:
        if not self._failed:
            self._failed = True
            self._tap.close()
            logger.warning("Playback filter unavailable. Continuing with microphone audio.")

    def push(self, frame: AudioFrame) -> AudioFrame | None:
        """Return the original capture timestamp, including through reference gaps."""
        self._pending.append(frame)
        if len(self._pending) <= _WAIT:
            return None
        paired = self._pending[-1 - _WAIT]
        original = self._pending.popleft() if len(self._pending) > _WAIT + _DELAY else None
        self._tail = max(0, self._tail - 1)
        if self._failed:
            return original
        try:
            mic = self._resampler.resample(paired, 16000, 1, 2, self._stream)
            if len(mic.data) != 640:
                raise ValueError("Expected a 20 ms microphone frame")
            self._dry.append(mic.data)
            clean = self._provider.process(mic, self._stream)
            if original is None:
                return None
            dry = self._dry.popleft()
            # Feed every block to the converter to keep its history continuous.
            output = self._resampler.resample(clean, original.sample_rate, 1, 2, self._stream)
            if clean.data == dry:
                # Preserve the full bandwidth of e.g. a 24 kHz microphone on bypass.
                return original
            self._tail = 1500 // BLOCK_MS
            if len(output.data) != len(original.data):
                raise ValueError("Unexpected playback filter output length")
            return replace(original, data=output.data)
        except Exception:
            self._disable()
            return original

    def finish(self) -> list[AudioFrame]:
        """Drain a finite dictation without capturing more audio or submitting padding."""
        if not self._pending:
            return []
        last = self._pending[-1]
        silence = replace(last, data=bytes(len(last.data)), metadata={})
        tail = [out for _ in range(_WAIT + _DELAY) if (out := self.push(silence)) is not None]
        self._pending.clear()
        return tail

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if not self._failed:
            self._tap.close()
        self._pending.clear()
        self._dry.clear()
        self._provider.close()
        self._resampler.close()
