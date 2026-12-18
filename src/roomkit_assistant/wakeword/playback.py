"""Optional Mac playback reference, opened and released on the wake worker."""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Iterator
from dataclasses import replace
from platform import mac_ver
from typing import TYPE_CHECKING

from roomkit_assistant import playback_filter

if TYPE_CHECKING:
    from roomkit.voice.audio_frame import AudioFrame
    from roomkit_devices import AudioCapture
    from roomkit_devices import AudioFrame as PlaybackBlock


logger = logging.getLogger(__name__)

_BLOCK_MS = 20
_BLOCK_NS = _BLOCK_MS * 1_000_000
# Let the OS deliver both blocks before matching their monotonic timestamps.
DELAY_MS = playback_filter.TAP_WAIT_MS
RESIDUAL_DELAY_MS = _BLOCK_MS
_MIC_BYTES = 640


def available() -> bool:
    """Check the local playback API without opening a tap or prompting for permission."""
    version, _, machine = mac_ver()
    if machine != "arm64" or not version or tuple(map(int, version.split(".")[:2])) < (14, 2):
        return False
    try:
        from roomkit_devices import AudioCapture, audio_capture_permission  # noqa: F401
    except ImportError:
        return False
    return True


def permission_denied() -> bool:
    """Check a previous macOS decision without requesting access."""
    from roomkit_devices import audio_capture_permission

    permission: str = audio_capture_permission()
    return permission == "denied"


def _open_capture(channels: int) -> AudioCapture:
    if not available():
        raise RuntimeError("Mac playback capture unavailable")
    import roomkit_devices as devices

    if permission_denied():
        raise PermissionError("System Audio Recording permission denied")
    # The system tap follows new processes and excludes this process.
    capture = devices.AudioCapture(
        system=True,
        sample_rate=16000,
        channels=channels,
        frame_ms=_BLOCK_MS,
        buffer_ms=400,
    )
    try:
        capture.start()
    except Exception:
        capture.stop()
        raise
    logger.debug("Using a local playback reference (%d channels)", channels)
    return capture


class SystemPlayback:
    """Nonblocking, timestamp-matched system tap shared by the listener and the lab."""

    def __init__(self, channels: int) -> None:
        self.channels = channels
        self._capture = _open_capture(channels)
        self._next: PlaybackBlock | None = None
        self._last_ns: int | None = None
        self.discontinuity = False

    def read(self, mic_ns: int) -> PlaybackBlock | None:
        self.discontinuity = False
        # Prefer consecutive samples. Do not skip a block just because the
        # two device clocks drifted across a rounding boundary.
        for _ in range(20):
            if self._next is None:
                self._next = self._capture.read(timeout=0)
                if self._next is None:
                    return None
            delta = self._next.timestamp_ns - mic_ns
            if delta > 2 * _BLOCK_NS:
                return None
            block, self._next = self._next, None
            if delta < -2_000_000:
                continue
            if self._last_ns is not None:
                gap = block.timestamp_ns - self._last_ns
                if abs(gap - _BLOCK_NS) > _BLOCK_NS // 2:
                    self.discontinuity = True
            self._last_ns = block.timestamp_ns
            return block
        return None

    def close(self) -> None:
        self._next = None
        try:
            self._capture.stop()
        except Exception:
            logger.warning("Could not stop playback reference", exc_info=True)


class PlaybackReference:
    """One listening interval. Only microphone frames can leave this object."""

    def __init__(self) -> None:
        from roomkit_devices import UnsupportedError

        # Never retry a permission denial or a lost device.
        try:
            self._tap = SystemPlayback(channels=2)
        except (UnsupportedError, ValueError):
            logger.info("Stereo playback unavailable, trying mono")
            self._tap = SystemPlayback(channels=1)
        self._filter = None
        self._path = None
        try:
            if self._tap.channels == 2 and playback_filter.supported():
                self._filter = playback_filter.PlaybackFilter(self._tap, "wake")
            else:
                from roomkit_assistant.wakeword.echo import PlaybackPath

                self._path = PlaybackPath(self._tap.channels)
        except Exception:
            self._tap.close()
            raise
        self._pending: deque[AudioFrame] = deque()
        # Keep at most four seconds of processed microphone for a wake replay.
        self._microphone: deque[AudioFrame] = deque(maxlen=4000 // _BLOCK_MS)
        self._denoised: deque[bytes] = deque(maxlen=self._microphone.maxlen)
        self._residual: deque[bytes] = deque(maxlen=self._microphone.maxlen)

    @property
    def delay_ms(self) -> int:
        return playback_filter.TOTAL_DELAY_MS if self._filter is not None else DELAY_MS

    @property
    def residual_frame(self) -> AudioFrame | None:
        # Overlap-add returns the preceding block. The first output is padding.
        if self._path is None or self._path.residual is None or len(self._microphone) < 2:
            return None
        return replace(self._microphone[-2], data=self._path.residual)

    @property
    def echo_detected(self) -> bool:
        if self._filter is not None:
            return self._filter.active
        return self._path is not None and self._path.confirmed

    def remember_denoised(self, frame: AudioFrame) -> None:
        """Keep a second version of the same microphone block for a combined match."""
        if self._filter is None:
            self._denoised.append(frame.data)

    def replay(self, delay_ms: int | None, *, residual: bool = False) -> Iterator[AudioFrame]:
        """Align the winning signal to capture timestamps, including sub-block delays."""
        audio = self._residual if residual else self._denoised
        # The SDK path always replays recognition audio, even for a denoised hit.
        if self._filter is not None or delay_ms is None or len(audio) != len(self._microphone):
            yield from self._microphone
            return
        samples = b"".join(audio)
        offset = delay_ms * _MIC_BYTES // _BLOCK_MS
        for frame in self._microphone:
            end = offset + len(frame.data)
            # The filter has not emitted the last few blocks. Keep their
            # echo-reduced audio so a request following the phrase is intact.
            yield replace(frame, data=samples[offset:end]) if end <= len(samples) else frame
            offset = end

    def _reset_echo(self) -> None:
        if self._path is not None:
            self._path.reset()
        self._microphone.clear()
        self._denoised.clear()
        self._residual.clear()

    def process(self, frame: AudioFrame) -> AudioFrame | None:
        if self._filter is not None:
            result = self._filter.push(frame)
            if result is None or not self._filter.active:
                self._microphone.clear()
                return None
            self._microphone.append(result)
            return result
        assert self._path is not None
        self._pending.append(frame)
        if len(self._pending) <= DELAY_MS // _BLOCK_MS:
            return None
        mic = self._pending.popleft()
        stamp = mic.metadata.get("captured_at")
        if stamp is None:
            self._reset_echo()
            return None
        block = self._tap.read(round(stamp * 1e9))
        if (
            block is None
            or (self._tap.discontinuity and self._path.running)
            or (block.sample_rate, block.channels, block.sample_width)
            != (16000, self._tap.channels, 2)
        ):
            # Return a gap so the wake worker also clears both playback decoders.
            self._reset_echo()
            return None
        was_confirmed = self._path.confirmed
        filtered = self._path.process(block.data, mic.data)
        if filtered is None:
            self._reset_echo()
            return None
        result = replace(mic, data=filtered)
        if self._path.confirmed:
            if not was_confirmed:
                logger.info("Wake word detected speaker echo and started cancelling it")
            self._microphone.append(result)
            if self._path.residual is not None:
                self._residual.append(self._path.residual)
        return result

    def close(self) -> None:
        self._pending.clear()
        self._reset_echo()
        if self._filter is not None:
            self._filter.close()
        else:
            self._tap.close()
