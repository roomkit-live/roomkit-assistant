"""Lab-only stereo echo cancellation using a sparse acoustic impulse response."""

from __future__ import annotations

import numpy as np

from roomkit_assistant.wakeword.residual import ResidualSuppressor

_BLOCK = 320  # 20 ms, 16 kHz
_HISTORY = 16384
_DELAYS = 4096  # Search up to 256 ms including the playback device delay.
_CHECK = 2048  # Reserve the latest 128 ms to validate the fit.
_END = _HISTORY - _CHECK
_TAPER = np.hanning(_END - _DELAYS)
_MAX_TAPS = 80
_STEREO = 2 * _DELAYS


class RoomPath:
    """Learn a few delayed copies of each speaker, including level-dependent ones."""

    def __init__(self) -> None:
        self._speaker = np.zeros((4, _HISTORY))
        self._mic = np.zeros(_HISTORY)
        self.reset()

    def reset(self) -> None:
        self._speaker.fill(0)
        self._mic.fill(0)
        self._taps = np.empty(0, dtype=np.intp)
        self._weights = np.empty(0)
        self._blocks = self._quiet = 0
        self._suppressor = ResidualSuppressor()
        self.confirmed = False
        self.residual: bytes | None = None
        self.delay_ms: float | None = None

    @property
    def running(self) -> bool:
        return self._blocks > 0

    def _samples(self, taps: np.ndarray, start: int, stop: int) -> np.ndarray:
        # Index one contiguous window per tap without a large per-sample index.
        # The first _DELAYS samples are history, so delays never wrap around.
        channel, delay = np.divmod(taps, _DELAYS)
        windows = np.lib.stride_tricks.sliding_window_view(self._speaker, stop - start, axis=1)
        return np.asarray(windows[channel, start - delay])

    def _learn(self) -> None:
        # Look for delays that explain the remaining error. Normalize each
        # frequency to avoid selecting only peaks in the bass line.
        predicted = self._weights @ self._samples(self._taps, _DELAYS, _HISTORY)
        error = self._mic[_DELAYS:] - predicted
        signal = np.fft.rfft(_TAPER * error[:-_CHECK], _HISTORY)
        ref = np.fft.rfft(self._speaker[:2, :_END], _HISTORY)
        power = (np.abs(ref) ** 2).sum(axis=0)
        scale = power + np.abs(signal) ** 2 + 0.0001 * power.mean() + 1e-7
        cross = np.fft.irfft(signal * ref.conj() / scale)
        # The error starts _DELAYS samples later than the reference.
        peaks = np.abs(cross[:, -_DELAYS:]).ravel()
        if not self.confirmed and peaks.max() < 0.012:
            return
        new = np.argpartition(peaks, -12)[-12:]
        delays = np.union1d(new, self._taps % _STEREO)
        taps = np.concatenate((delays, delays + _STEREO))

        # Ridge regression keeps highly correlated left/right channels stable.
        inputs = self._samples(taps, _DELAYS, _END)
        gram = inputs @ inputs.T
        gram.flat[:: len(taps) + 1] += 0.001 * gram.diagonal().mean() + 1e-7
        weights = np.linalg.solve(gram, inputs @ self._mic[_DELAYS:_END])
        # Prefer linear taps when trimming weak distortion corrections.
        strength = np.abs(weights) * np.where(taps >= _STEREO, 0.25, 1.0)
        limit = min(len(taps), _MAX_TAPS)
        keep = np.argpartition(strength, -limit)[-limit:]
        keep = keep[np.abs(weights[keep]) > 0.004]
        if not len(keep):
            return
        taps, weights = taps[keep], weights[keep]
        trial = self._mic[_END:] - weights @ self._samples(taps, _END, _HISTORY)
        previous = error[-_CHECK:]
        if trial @ trial >= previous @ previous:
            return
        self._taps, self._weights = taps, weights
        self.delay_ms = float(taps[strength[keep].argmax()] % _DELAYS) / 16

    def process(self, playback: bytes, microphone: bytes) -> bytes | None:
        if len(playback) != 4 * _BLOCK or len(microphone) != 2 * _BLOCK:
            self.reset()
            return None
        self._quiet = self._quiet + 1 if not playback.strip(b"\x00") else 0
        if self._quiet and (not self.running or self._quiet >= 75):
            self.reset()
            return None
        # Update every 200 ms, using only earlier blocks.
        if self._blocks >= 40 and self._blocks % 10 == 0:
            self._learn()
        self._blocks += 1
        stereo = np.frombuffer(playback, "<i2").reshape(-1, 2).T / 32768.0
        mic = np.frombuffer(microphone, "<i2") / 32768.0
        self._speaker[:, :-_BLOCK] = self._speaker[:, _BLOCK:]
        self._speaker[:2, -_BLOCK:] = stereo
        # A second basis per channel lets the fit model soft limiting at
        # high levels. Center the multiplier to reduce collinearity.
        self._speaker[2:, -_BLOCK:] = stereo * (4 * np.abs(stereo) - 0.65)
        self._mic[:-_BLOCK] = self._mic[_BLOCK:]
        self._mic[-_BLOCK:] = mic

        output = microphone
        if len(self._taps):
            echo = self._weights @ self._samples(self._taps, _HISTORY - _BLOCK, _HISTORY)
            energy = echo @ echo
            if energy > 1e-8 and echo @ mic > 0.68 * np.sqrt(energy * (mic @ mic)):
                reduced = mic - echo
                if reduced @ reduced < mic @ mic:
                    output = (
                        np.rint(np.clip(reduced * 32768, -32768, 32767)).astype("<i2").tobytes()
                    )
                    self.confirmed = True
        if self.confirmed:
            self.residual = self._suppressor.process(microphone, output)
        return output
