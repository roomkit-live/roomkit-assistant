"""RoomKit's conversation echo canceller on the lab's paired audio clock."""

from __future__ import annotations

from roomkit.voice.audio_frame import AudioFrame
from roomkit.voice.pipeline.aec import WebRTCAECProvider

_STREAM = "wake-lab"


class WebRTCPath:
    """Keep one adaptive echo estimate across prompts in a condition."""

    def __init__(self) -> None:
        # Leave delay estimation to WebRTC. Noise suppression is scored separately.
        self._aec = WebRTCAECProvider(sample_rate=16000)
        self._gain = WebRTCAECProvider(sample_rate=16000, enable_agc=True)
        self.running = False

    def process(self, reference: bytes, mic: AudioFrame) -> tuple[AudioFrame, AudioFrame]:
        if not self.running:
            self._aec.set_stream_active(_STREAM, True)
            # RoomKit keeps capture effects active while AEC is bypassed.
            # Both branches must start from the very same echo-cancelled block.
            self._gain.set_stream_active(_STREAM, False)
            self.running = True
        self._aec.feed_reference(AudioFrame(data=reference, sample_rate=16000), _STREAM)
        result = self._aec.process(mic, _STREAM)
        # RoomKit can bypass a failed processor to keep a conversation running.
        # In the lab this would incorrectly credit the raw mic to WebRTC.
        if not result.metadata.get("echo_cancelled"):
            raise RuntimeError("WebRTC AEC bypassed a microphone block. Comparison stopped.")
        amplified = self._gain.process(result, _STREAM)
        if not amplified.metadata.get("automatic_gain_control"):
            raise RuntimeError("WebRTC gain control bypassed a block. Comparison stopped.")
        return result, amplified

    def reset(self) -> None:
        self._aec.reset(_STREAM)
        self._gain.reset(_STREAM)
        self.running = False

    def close(self) -> None:
        self._aec.close()
        self._gain.close()
