"""Residual echo suppression after the stereo filter."""

from __future__ import annotations

import numpy as np

_BLOCK = 320
_WINDOW = np.sin(np.pi * (np.arange(2 * _BLOCK) + 0.5) / (2 * _BLOCK))


class ResidualSuppressor:
    """Estimate remaining music from the cancelled component in each frequency band.

    A 40 ms analysis window with 50% overlap adds one block of delay. Only the
    reduced microphone spectrum contributes phase or samples to the output.
    """

    def __init__(self) -> None:
        self._signal = np.zeros((2, 2 * _BLOCK))
        self._tail = np.zeros(_BLOCK)
        self._music = np.zeros(_BLOCK + 1)
        self._ratios = np.zeros((40, _BLOCK + 1))
        self._blocks = 0

    def process(self, mic: bytes, reduced: bytes) -> bytes:
        audio = np.frombuffer(reduced, "<i2") / 32768.0
        self._signal[:, :_BLOCK] = self._signal[:, _BLOCK:]
        self._signal[0, _BLOCK:] = audio
        self._signal[1, _BLOCK:] = np.frombuffer(mic, "<i2") / 32768.0 - audio
        signal, echo = np.fft.rfft(self._signal * _WINDOW)
        # Hold the estimated music briefly across gaps in the linear filter.
        self._music = np.maximum(0.65 * self._music, np.abs(echo) ** 2)
        power = np.abs(signal) ** 2
        # Use a low percentile to limit the influence of independent speech.
        self._ratios[self._blocks % len(self._ratios)] = power / (self._music + 1e-6)
        self._blocks += 1
        count = min(self._blocks, len(self._ratios))
        index = count // 3
        ratio = np.partition(self._ratios[:count], index, axis=0)[index]
        estimate = self._music * np.minimum(1.0, ratio)
        gain = np.clip(1 - 2.5 * estimate / (power + 1e-8), 0.06, 1.0)
        clean = np.fft.irfft(signal * gain) * _WINDOW
        output = clean[:_BLOCK] + self._tail
        self._tail = clean[_BLOCK:]
        return np.clip(np.rint(output * 32768), -32768, 32767).astype("<i2").tobytes()
