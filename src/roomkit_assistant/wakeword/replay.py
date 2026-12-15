"""Keep the microphone that triggered a wake audible during session startup."""

from __future__ import annotations

import logging
from dataclasses import replace

from roomkit.voice.audio_frame import AudioFrame
from roomkit.voice.capture import (
    CaptureFrameCallback,
    CaptureMark,
    CaptureSubscription,
    LocalMicSource,
)

logger = logging.getLogger(__name__)


class WakeMicSource(LocalMicSource):
    """Replace only matching microphone blocks in one wake mark's replay."""

    _wake_audio: tuple[CaptureMark, dict[float, bytes]] | None = None

    def prepare_replay(self, mark: CaptureMark, microphone: dict[float, bytes]) -> None:
        self._wake_audio = (mark, microphone) if microphone else None

    def discard_replay(self) -> None:
        self._wake_audio = None

    def stop(self) -> None:
        self.discard_replay()
        super().stop()

    def subscribe(
        self,
        callback: CaptureFrameCallback,
        *,
        since: CaptureMark | None = None,
        name: str | None = None,
    ) -> CaptureSubscription:
        pending = self._wake_audio
        if pending is None or since != pending[0]:
            return super().subscribe(callback, since=since, name=name)

        self.discard_replay()
        microphone = pending[1]
        replaced = 0

        def deliver(frame: AudioFrame) -> None:
            nonlocal replaced
            if microphone and frame.metadata.get("replayed"):
                stamp = frame.metadata.get("captured_at")
                data = microphone.pop(stamp, None) if stamp is not None else None
                if data is not None and len(data) == len(frame.data):
                    frame = replace(frame, data=data)
                    replaced += 1
            callback(frame)

        # RoomKit delivers the backlog synchronously before returning. Live
        # audio continues on this subscription with the original device data.
        try:
            return super().subscribe(deliver, since=since, name=name)
        finally:
            microphone.clear()
            logger.info("Replayed %d microphone blocks with playback echo reduced", replaced)
