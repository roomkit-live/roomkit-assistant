"""Optional local playback suppression after the session's own echo canceller."""

from __future__ import annotations

import logging
from dataclasses import replace

from roomkit.voice import AudioFrame, pipeline
from roomkit.voice.pipeline import DenoiserProvider, VADProvider

from roomkit_assistant import playback_filter
from roomkit_assistant.wakeword import playback

logger = logging.getLogger(__name__)


def unavailable_reason() -> str | None:
    if not playback.available():
        return "Requires roomkit-devices on an Apple silicon Mac with macOS 14.2 or later."
    if not playback_filter.supported():
        return "Requires a RoomKit version with stereo playback suppression."
    if playback.permission_denied():
        return (
            "Allow this app in System Settings → Privacy & Security → "
            "Screen & System Audio Recording, then restart it."
        )
    return None


def enabled(settings: dict) -> bool:
    return settings.get("cancel_playback") is True and unavailable_reason() is None


def open_filter(stream: str) -> playback_filter.PlaybackFilter | None:
    """Called once on a worker, when this stream first has microphone audio."""
    try:
        tap = playback.SystemPlayback(channels=2)
        try:
            return playback_filter.PlaybackFilter(tap, stream)
        except Exception:
            tap.close()
            raise
    except Exception:
        logger.warning("Cannot open Mac playback. Continuing with microphone audio.")
        return None


class SessionPlayback(DenoiserProvider):
    """One tap per active local stream. The pipeline owns this stage and its child."""

    def __init__(self, denoiser: DenoiserProvider | None) -> None:
        self._next = denoiser
        self._streams: dict[str, playback_filter.PlaybackFilter | None] = {}
        self._closed = False

    @property
    def name(self) -> str:
        return "playback" if self._next is None else f"playback+{self._next.name}"

    def process(self, frame: AudioFrame, stream: str) -> AudioFrame:
        if self._closed:
            return frame
        if stream not in self._streams:
            self._streams[stream] = open_filter(stream)
        stage = self._streams[stream]
        if stage is not None:
            output = stage.push(frame)
            data = output.data if output is not None else bytes(len(frame.data))
            frame = replace(frame, data=data, metadata=frame.metadata.copy())
        return self._next.process(frame, stream) if self._next is not None else frame

    def reset(self, stream: str) -> None:
        stage = self._streams.pop(stream, None)
        if stage is not None:
            stage.close()
        if self._next is not None:
            self._next.reset(stream)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for stage in self._streams.values():
            if stage is not None:
                stage.close()
        self._streams.clear()
        if self._next is not None:
            self._next.close()


def voice_processing(
    settings: dict,
    denoiser: DenoiserProvider | None,
    vad: VADProvider | None,
) -> tuple[DenoiserProvider | None, VADProvider | None]:
    """Keep DPDFNet on a detection copy when the local detector sets turn boundaries."""
    if not enabled(settings):
        return denoiser, vad
    if settings.get("denoise") == "dpdfnet" and vad is not None and denoiser is not None:
        vad = pipeline.DenoisedVADProvider(vad, denoiser, delay_ms=50)
        denoiser = None
    return SessionPlayback(denoiser), vad
