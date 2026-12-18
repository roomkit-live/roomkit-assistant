"""Exercise the lab stereo filter with generated 20 ms blocks only."""

import numpy as np
import pytest

from roomkit_assistant.wakeword.lab.subbands import SubbandPath


def _samples(data):
    return np.frombuffer(data, "<i2").astype(float)


def test_no_reference_preserves_microphone_and_reset_clears_tail():
    filt = SubbandPath()
    rng = np.random.default_rng(39)
    raw = rng.integers(-16000, 16000, size=(8, 320), dtype="<i2")
    blocks = [filt.process(bytes(1280), chunk.tobytes()) for chunk in raw]
    assert b"".join(b.amplified for b in blocks) == bytes(640 * 3) + raw[:-3].tobytes()
    assert filt.delay_ms is None
    filt.reset()
    assert filt.process(bytes(1280), bytes(640)).amplified == bytes(640)


def test_stereo_echo_reduction_preserves_an_independent_signal():
    rng = np.random.default_rng(231)
    samples = 5 * 16000
    stereo = rng.normal(0, 3000, (samples, 2)).astype("<i2")
    echo = 0.65 * np.roll(stereo[:, 0], 769) + 0.3 * np.roll(stereo[:, 1], 807)
    echo[:807] = 0
    voice = np.zeros(samples)
    voice[48000:56000] = rng.normal(0, 900, 8000)
    mic = np.rint(echo + voice).astype("<i2")
    filt = SubbandPath()
    blocks = [
        filt.process(x.tobytes(), y.tobytes())
        for x, y in zip(stereo.reshape(-1, 320, 2), mic.reshape(-1, 320), strict=True)
    ]
    assert filt.delay_ms == pytest.approx(769 / 16, abs=0.1)
    aligned = blocks[filt.latency_blocks :]
    clean = _samples(b"".join(b.suppressed for b in aligned))
    loud = _samples(b"".join(b.amplified for b in aligned))
    quiet = slice(32000, 46000)
    speech = slice(48000, 56000)
    assert clean[quiet].std() < mic[quiet].std() / 5
    assert np.corrcoef(loud[speech], voice[speech])[0, 1] > 0.75
    assert loud[speech].std() / clean[speech].std() == pytest.approx(10**0.6, abs=0.02)
    assert abs(loud).max() <= 29492
    with pytest.raises(ValueError):
        filt.process(bytes(640), bytes(640))
    assert filt.delay_ms is None
    assert filt.process(bytes(1280), bytes(640)).amplified == bytes(640)


@pytest.mark.parametrize("gain", [-1, 25, float("nan")])
def test_invalid_gain(gain):
    with pytest.raises(ValueError):
        SubbandPath(gain)
