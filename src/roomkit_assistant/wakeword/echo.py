"""Estimate the loudspeaker paths from paired 20 ms blocks at 16 kHz."""

from __future__ import annotations

import logging

import numpy as np

from roomkit_assistant.wakeword.residual import ResidualSuppressor

logger = logging.getLogger(__name__)

# A 256 ms window resolves up to 128 ms of playback delay.
_WINDOW = 4096
_LAG = _WINDOW // 2
_BLOCK = 320
_TAPER = np.hanning(_WINDOW)


class PlaybackEcho:
    """Predict mono microphone echo from one or two interleaved playback channels."""

    def __init__(self, channels: int = 1) -> None:
        if channels not in (1, 2):
            raise ValueError("Expected mono or stereo playback")
        self._channels = channels
        self._reference = np.zeros((channels, _WINDOW + _LAG))
        self._mic = np.zeros(_WINDOW)
        self._power = np.zeros((channels, _WINDOW // 2 + 1))
        self._cross = np.zeros_like(self._power, dtype=complex)
        self._response = np.zeros_like(self._cross)
        self._coupling = np.zeros(_WINDOW // 2 + 1, dtype=complex)
        self._delay: int | None = None
        self._blocks = 0

    @property
    def delay_ms(self) -> float | None:
        """Delay relative to the paired playback block, including any clock offset."""
        return self._delay / 16 if self._delay is not None else None

    def _align(self) -> None:
        # GCC-PHAT gives each frequency an equal vote on the delay. Otherwise
        # the bass line can dominate the peaks in the cross-correlation.
        ref = np.fft.rfft(self._reference[:, -_WINDOW:])
        cross = np.fft.rfft(self._mic) * ref.conj()
        peaks = np.abs(np.fft.irfft(cross / (np.abs(cross) + 1e-4))[:, :_LAG])
        delay = int(np.argmax(peaks)) % _LAG
        if peaks[:, delay].max() < 0.11:
            return
        if self._delay is not None:
            if abs(delay - self._delay) <= 12:
                return
            # The channels can share instruments with different timing. A
            # louder peak on the other channel need not mean the device moved.
            # Keep the learned responses while the old peak is still present.
            if self._channels == 2 and peaks[:, self._delay].max() >= 0.08:
                return
        self._delay = delay
        self._cross.fill(0)
        self._power.fill(0)
        self._response.fill(0)
        self._coupling.fill(0)

    def _transfer(self, ref: np.ndarray) -> np.ndarray:
        """Solve for the speaker responses, accounting for correlated stereo content."""
        floor = 5e-5 * max(1.0, self._power.mean())
        if self._channels == 1:
            return self._cross / (self._power + floor)
        # Solve a 2x2 system per frequency. The diagonal loading keeps the
        # solution finite even when both speakers play the same signal.
        self._coupling = 0.9 * self._coupling + 0.1 * ref[0].conj() * ref[1]
        ridge = floor + 0.001 * self._power.sum(axis=0)
        left, right = self._power + ridge
        determinant = left * right - np.abs(self._coupling) ** 2
        a, b = self._cross
        return np.asarray(
            np.stack((right * a - self._coupling * b, left * b - self._coupling.conj() * a))
            / determinant
        )

    def _learn(self, reference: np.ndarray) -> None:
        # Smooth across blocks so independent speech has little influence on the fit.
        ref = np.fft.rfft(reference * _TAPER)
        self._power = 0.9 * self._power + 0.1 * np.abs(ref) ** 2
        self._cross = 0.9 * self._cross + 0.1 * np.fft.rfft(self._mic * _TAPER) * ref.conj()
        impulse = np.fft.irfft(self._transfer(ref))
        # Retain the direct paths and early reflections (60 ms).
        impulse[:, 960:] = 0
        early = impulse[:, :960]
        threshold = max(1e-6, 0.05 * np.max(np.abs(early)))
        early *= np.minimum(1.0, (early / threshold) ** 2)
        self._response = np.fft.rfft(impulse)

    def process(self, playback: bytes, microphone: bytes) -> bytes:
        if len(playback) != self._channels * _BLOCK * 2 or len(microphone) != _BLOCK * 2:
            raise ValueError("Expected 20 ms PCM16 blocks at 16 kHz")
        self._reference[:, :-_BLOCK] = self._reference[:, _BLOCK:]
        pcm = np.frombuffer(playback, dtype="<i2").reshape(-1, self._channels)
        self._reference[:, -_BLOCK:] = pcm.T / 32768.0
        self._mic[:-_BLOCK] = self._mic[_BLOCK:]
        self._mic[-_BLOCK:] = np.frombuffer(microphone, dtype="<i2") / 32768.0
        self._blocks += 1
        if self._blocks % 5 == 0 and self._blocks >= 15:
            self._align()
        if self._delay is None:
            return microphone
        # Leave 2.5 ms of headroom for shifts in the acoustic path.
        start = _LAG - max(0, self._delay - 40)
        reference = self._reference[:, start : start + _WINDOW]
        predicted = np.fft.irfft((np.fft.rfft(reference) * self._response).sum(axis=0))[-_BLOCK:]
        mic = self._mic[-_BLOCK:]
        if self._channels == 2:
            # Track short speaker gain changes only when the prediction is
            # strongly correlated with the mic. Keep independent speech out
            # of the gain estimate during double talk.
            power = float(predicted @ predicted)
            match = float(mic @ predicted)
            if power > 1e-8 and match > 0.68 * np.sqrt(power * (mic @ mic)):
                predicted *= min(1.5, max(0.5, match / power))
        residual = mic - predicted
        if self._blocks % 3 == 0:
            self._learn(reference)
        # A disconnected player or a changed output must never add sound.
        if residual @ residual >= mic @ mic:
            return microphone
        return np.clip(residual * 32768, -32768, 32767).astype("<i2").tobytes()


class PlaybackPath:
    """Pair a mono mic with one or two speaker channels on a single worker.

    The inputs may have different channel counts. Keep this local to capture,
    upstream of RoomKit's format-matched voice pipeline (RFC §12.3.4).
    """

    def __init__(self, channels: int) -> None:
        if channels not in (1, 2):
            raise ValueError("Expected mono or stereo playback")
        self.channels = channels
        self._silence = bytes(_BLOCK * 2 * channels)
        self._echo: PlaybackEcho | None = None
        self._suppressor: ResidualSuppressor | None = None
        self.residual: bytes | None = None
        self.reset()

    @property
    def running(self) -> bool:
        return self._echo is not None

    @property
    def delay_ms(self) -> float | None:
        return self._echo.delay_ms if self._echo else None

    def reset(self) -> None:
        self._echo = None
        self._suppressor = None
        self._failed = False
        self.residual = None
        self._quiet = 0
        self.confirmed = False

    def process(self, playback: bytes, microphone: bytes) -> bytes | None:
        """Return only microphone audio, or None to stand down the extra decoders."""
        if len(playback) != len(self._silence) or len(microphone) != _BLOCK * 2:
            self.reset()
            return None
        # Leave a short tail to finish a phrase when music stops mid-word.
        self._quiet = self._quiet + 1 if playback == self._silence else 0
        if self._quiet and (self._echo is None or self._quiet * 20 >= 1500):
            self.reset()
            return None
        if self._echo is None:
            self._echo = PlaybackEcho(self.channels)
        result = self._echo.process(playback, microphone)
        if result != microphone:
            self.confirmed = True
        if self.confirmed and self.channels == 2 and not self._failed:
            try:
                if self._suppressor is None:
                    self._suppressor = ResidualSuppressor()
                self.residual = self._suppressor.process(microphone, result)
            except Exception:
                self._failed = True
                self._suppressor = None
                self.residual = None
                logger.warning("Continuing without residual echo suppression", exc_info=True)
        return result
