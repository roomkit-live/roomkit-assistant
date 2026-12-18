"""Experimental stereo cancellation and post-filter gain on paired lab blocks.

All input is local PCM16 at 16 kHz. The overlap-add output lags capture by
three 20 ms blocks. The filter never needs the wake phrase or cue schedule.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

_HOP = 320
_SIZE = 4 * _HOP
_BINS = _SIZE // 2 + 1
_WINDOW = np.sqrt(np.hanning(_SIZE + 1)[:-1])
_HISTORY = 20 * _HOP
_TAPER = np.hanning(_HISTORY)
_DECAY = np.exp(-0.02)  # one-second time constant
_BASIS = 8  # four overlapping spectra of each of the mid and side signals
_RIDGE = np.eye(_BASIS) * 0.004


def _pcm(samples: np.ndarray) -> bytes:
    return np.clip(np.rint(samples * 32768), -32768, 32767).astype("<i2").tobytes()


def _power(spectrum: np.ndarray) -> np.ndarray:
    power = np.abs(spectrum) ** 2
    # Smooth adjacent bins without wrapping the high end into DC.
    return np.convolve(np.pad(power, 1, mode="edge"), [0.25, 0.5, 0.25], mode="valid")


@dataclass(frozen=True)
class FilterBlock:
    cancelled: bytes
    suppressed: bytes
    amplified: bytes


class SubbandPath:
    """One stream of stereo playback and mono microphone audio for comparison."""

    latency_blocks = 3

    def __init__(self, gain_db: float = 12.0) -> None:
        if not 0 <= gain_db <= 24:
            raise ValueError("Use a gain between 0 and 24 dB")
        self._gain = 10 ** (gain_db / 20)
        self.reset()

    def reset(self) -> None:
        self._mic = np.zeros(_HISTORY)
        self._ref = np.zeros((_HISTORY, 2))
        self._blocks = 0
        self._lag: int | None = None
        self._tail = np.zeros((2, _SIZE))
        self._reset_model()

    def _reset_model(self) -> None:
        self._aligned = np.zeros((_SIZE, 2))
        self._spectra = np.zeros((_BINS, 2, 4), complex)
        self._cov = np.zeros((_BINS, _BASIS, _BASIS), complex)
        self._cross = np.zeros((_BINS, _BASIS, 1), complex)
        self._removed = np.zeros((60, _BINS))
        self._log_ratio = np.full((75, _BINS), np.log(3.0))

    @property
    def delay_ms(self) -> float | None:
        """Alignment of the input blocks before correcting for timestamp skew."""
        return self._lag / 16 if self._lag is not None else None

    def _align(self) -> None:
        signal = np.fft.rfft(self._mic * _TAPER, 8192)
        ref = np.fft.rfft(self._ref * _TAPER[:, None], 8192, axis=0)
        cross = signal[:, None] * ref.conj()
        correlation = np.fft.irfft(cross / (abs(cross) + 1e-4), axis=0)
        peaks = np.abs(correlation[:2600]).max(axis=1)
        lag = int(peaks.argmax())
        # Keep the fit when adjacent peaks exchange places.
        if peaks[lag] > 0.11 and (self._lag is None or abs(self._lag - lag) > 12):
            self._lag = lag
            self._reset_model()

    def _cancel(self, mic: np.ndarray) -> np.ndarray:
        left, right = self._aligned.T
        mid_side = np.stack((left + right, left - right), axis=1) * 0.5
        self._spectra[:, :, 1:] = self._spectra[:, :, :-1]
        self._spectra[:, :, 0] = np.fft.rfft(mid_side * _WINDOW[:, None], axis=0)
        x = self._spectra.reshape(_BINS, _BASIS)
        # Fit a small stereo transfer function per frequency. Reduce the
        # influence of bins dominated by sounds absent from playback.
        weight = 1 / (np.mean(abs(x) ** 2, axis=1) + 0.1 * abs(mic) ** 2 + 0.001)
        obs = x.conj()[:, :, None] * weight[:, None, None]
        self._cov *= _DECAY
        self._cov += obs * x[:, None, :]
        self._cross *= _DECAY
        self._cross += obs * mic[:, None, None]
        scale = self._cov.trace(axis1=1, axis2=2).real / _BASIS + 0.01
        fit = np.linalg.solve(self._cov + scale[:, None, None] * _RIDGE, self._cross)
        return np.asarray(mic - (x * fit[:, :, 0]).sum(axis=1))

    def _suppress(self, error: np.ndarray, removed: np.ndarray) -> np.ndarray:
        # Estimate how much of the removed music still leaks into each bin.
        self._removed[1:] = self._removed[:-1]
        self._removed[0] = _power(removed)
        recent = self._removed[:3].mean(axis=0)
        floor = self._removed.mean(axis=0) * 0.02 + 1e-8
        power = _power(error)
        self._log_ratio[1:] = self._log_ratio[:-1]
        self._log_ratio[0] = np.log(np.clip(power / (recent + floor), 1e-6, 3))
        leakage = recent * np.exp(self._log_ratio.mean(axis=0))
        mask = power / (power + 2 * leakage + 1e-10)
        return error * np.maximum(0.025, mask**2)

    def process(self, playback: bytes, microphone: bytes) -> FilterBlock:
        if len(playback) != _HOP * 4 or len(microphone) != _HOP * 2:
            self.reset()
            raise ValueError("Expected paired 20 ms stereo and mono PCM16 blocks")
        if self._blocks >= 20 and self._blocks % 5 == 0:
            self._align()
        self._blocks += 1
        self._mic[:-_HOP] = self._mic[_HOP:]
        self._mic[-_HOP:] = np.frombuffer(microphone, "<i2") / 32768.0
        self._ref[:-_HOP] = self._ref[_HOP:]
        self._ref[-_HOP:] = np.frombuffer(playback, "<i2").reshape(-1, 2) / 32768.0
        mic = np.fft.rfft(self._mic[-_SIZE:] * _WINDOW)
        if self._lag is not None and not self._ref.any():
            self._lag = None
            self._reset_model()
        if self._lag is None:
            error = clean = mic
        else:
            # One early block allows for path changes. Never read ahead.
            end = _HISTORY - max(self._lag - _HOP, 0)
            self._aligned[:-_HOP] = self._aligned[_HOP:]
            self._aligned[-_HOP:] = self._ref[end - _HOP : end]
            error = self._cancel(mic)
            clean = self._suppress(error, mic - error)
        self._tail += np.fft.irfft(np.stack((error, clean))) * _WINDOW * 0.5
        first, second = self._tail[:, :_HOP].copy()
        self._tail[:, :-_HOP] = self._tail[:, _HOP:]
        self._tail[:, -_HOP:] = 0
        # Apply gain only after suppression, with a soft knee above -6 dBFS.
        out = second.copy()
        if self._lag is not None:
            out *= self._gain
            large = np.abs(out) > 0.5
            excess = np.abs(out[large]) - 0.5
            out[large] = np.sign(out[large]) * (0.5 + 0.4 * np.tanh(excess / 0.4))
        return FilterBlock(_pcm(first), _pcm(second), _pcm(out))
