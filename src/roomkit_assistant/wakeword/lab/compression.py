"""A lab-only alternative for speakers that limit loud playback peaks."""

from __future__ import annotations

import numpy as np

CURRENT = frozenset({"raw", "raw+noise", "stereo", "stereo+noise", "residual"})
ALTERNATIVE = frozenset(
    {"raw", "raw+noise", "compressed", "compressed+noise", "compressed_residual"}
)


def compressed_reference(stereo: np.ndarray) -> bytes:
    """Soft-limit each speaker independently while retaining small-signal gain."""
    knee = 8192  # One quarter of PCM16 full scale.
    return np.rint(knee * np.tanh(stereo / knee)).astype("<i2").tobytes()


class ReferenceChoice:
    """Choose between two warm decoder groups using only past microphone power."""

    def __init__(self) -> None:
        self._advantage = 0.0

    def select(self, power: dict[str, float]) -> frozenset[str]:
        if "stereo" not in power or "compressed" not in power:
            self._advantage = 0.0
            return CURRENT
        # A steady 2:1 power ratio (3 dB) gives a normalized difference of 1/3.
        # Decide before updating so a hit cannot influence its own selection.
        selected = ALTERNATIVE if self._advantage > 1 / 3 else CURRENT
        normal = power["stereo"]
        limited = power["compressed"]
        # Smooth over roughly one second. Silence and independent speech give
        # little weight to either reference. A single loud peak has bounded impact.
        difference = (normal - limited) / (normal + limited + 1e-8)
        self._advantage += 0.02 * (difference - self._advantage)
        return selected
