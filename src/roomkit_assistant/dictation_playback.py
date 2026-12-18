"""Finite dictation capture with playback suppression and an explicit final drain."""

from __future__ import annotations

import asyncio
from typing import Any

from roomkit.voice import AudioFrame, AudioReceivedCallback, VoiceSession
from roomkit.voice.backends import LocalAudioBackend

from roomkit_assistant import session_playback
from roomkit_assistant.dictation_stream import DictationStream


class PlaybackDictationBackend(LocalAudioBackend):
    """One dictation per backend. Send clean frames to any of the three STT paths."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._frames: asyncio.Queue[AudioFrame | None] = asyncio.Queue(
            DictationStream.MAX_FRAMES + 1
        )
        self._worker: asyncio.Task[None] | None = None
        self._discard = False
        self._finished = False
        self._overflow = False

    @property
    def auto_connect(self) -> bool:
        return False

    def on_audio_received(self, callback: AudioReceivedCallback) -> None:
        # LocalAudioBackend posts this callback on the loop. Only enqueue there.
        def receive(session: VoiceSession, frame: AudioFrame) -> None:
            if self._discard or self._finished or self._overflow:
                return
            if self._worker is None:
                self._worker = asyncio.create_task(
                    self._process(session, callback), name="dictation_playback"
                )
            if self._frames.qsize() >= DictationStream.MAX_FRAMES:
                self._overflow = True
                return
            self._frames.put_nowait(frame)

        super().on_audio_received(receive)

    async def _process(self, session: VoiceSession, deliver: AudioReceivedCallback) -> None:
        stage = await asyncio.to_thread(session_playback.open_filter, session.id)
        try:
            while not self._discard and (frame := await self._frames.get()) is not None:
                clean = await asyncio.to_thread(stage.push, frame) if stage is not None else frame
                if clean is not None and not self._discard:
                    deliver(session, clean)
            if stage is not None and not self._discard:
                for last in await asyncio.to_thread(stage.finish):
                    if not self._discard:
                        deliver(session, last)
        finally:
            if stage is not None:
                await asyncio.to_thread(stage.close)

    async def stop_listening(self, session: VoiceSession) -> None:
        await super().stop_listening(session)
        # Deliver callbacks already posted by the device before ending the stream.
        await asyncio.sleep(0)
        if self._worker is not None:
            if not self._finished:
                self._finished = True
                self._frames.put_nowait(None)
            await asyncio.shield(self._worker)
            await asyncio.sleep(0)
        if self._overflow and not self._discard:
            raise RuntimeError("Playback filtering cannot keep up. Try a shorter dictation.")

    async def disconnect(self, session: VoiceSession) -> None:
        self._discard = True
        await super().disconnect(session)
