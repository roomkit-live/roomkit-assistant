"""A single outbound GPT-Live session. RoomKit owns the deferred media queue."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from roomkit.providers.openai import OpenAILiveProvider
from roomkit.voice.utils import pcm16_has_activity


class PhoneLiveProvider(OpenAILiveProvider):
    """Cue the model once while the approved call is ringing, if time permits."""

    picked_up = False
    greeting_requested = False
    greeting_buffered = False
    _greeting_finished = False

    async def connect(self, session: Any, **options: Any) -> None:
        await super().connect(session, **options)
        if self.picked_up or self.greeting_requested or self.greeting_buffered:
            return
        self.on_response_end(self._end_greeting)
        # The channel only accepts injections after join. At this stage use the
        # provider's instruction API. Its output still goes through the channel,
        # which holds media and tool callbacks until the SIP transport is ready.
        result = await self.inject_text(
            session,
            "Speak one short introduction now, identify yourself as an AI assistant "
            "and ask the requested question. Then wait silently for the recipient. "
            "Do not repeat the greeting or call tools while waiting.",
            role="system",
        )
        self.greeting_requested = result.status == "sent"

    def _end_greeting(self, session: Any) -> None:
        self._greeting_finished = True

    def on_audio(self, callback: Callable[..., Any]) -> None:
        def forward(session: Any, audio: bytes) -> Any:
            if not self.picked_up:
                if pcm16_has_activity(audio):
                    self.greeting_buffered = True
                elif self._greeting_finished:
                    # Silence after a finished greeting can otherwise add the
                    # rest of the ring time to playback. Keep pauses within it.
                    return None
            return callback(session, audio)

        super().on_audio(forward)
