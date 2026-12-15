"""A single outbound GPT-Live session. RoomKit owns the deferred media queue."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Sequence
from typing import Any

from roomkit.providers.openai import LiveDelegationPolicy, OpenAILiveProvider
from roomkit.voice.utils import pcm16_has_activity


def phone_policy(tools: Sequence[str]) -> LiveDelegationPolicy:
    """The live speaker must delegate even when it decides to finish on its own."""
    return LiveDelegationPolicy(
        backend_tools=tools,
        delegate_when=[
            "The recipient has answered the mission, declines, says goodbye or asks to hang up.",
            "You are ending the call yourself, including after saying goodbye in any language.",
            "You need an available phone control for this call.",
        ],
        guidance=(
            "After your last spoken words immediately delegate ending this call to the backend "
            "using finish_phone_call. Do this even when nobody asks you to hang up. "
            "Never wait in silence for the recipient to disconnect."
        ),
    )


# GPT-Live infers turn boundaries from quiet gaps. Allow a continuation or
# correction before treating a complete, unambiguous sign-off as final.
_GOODBYE_GRACE = 1.0
_GOODBYE = re.compile(
    r"(?:^|[.!…] )(?:(?:merci(?: beaucoup)?|thanks|thank you)[, ]+(?:(?:et|and) )?)?"
    r"(?:au revoir|goodbye|bye(?:[ -]bye)?)$"
)


class SpokenGoodbye:
    """End an answered phone call if the agent signs off but never uses its tool."""

    def __init__(self, provider: OpenAILiveProvider, finish: Callable[[], None]) -> None:
        self._finish = finish
        self._heard = False
        self._speaking = False
        self._signed_off = False
        self._timer: asyncio.TimerHandle | None = None
        provider.on_response_start(self._response)
        provider.on_speech_start(self._speech)
        provider.on_transcription(self._transcript)

    def cancel(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _response(self, session: Any) -> None:
        self.cancel()
        self._signed_off = False

    def _speech(self, session: Any) -> None:
        self.cancel()
        self._speaking = True

    def _transcript(self, session: Any, text: str, role: str, final: bool) -> None:
        if not final or role not in ("user", "assistant") or not text.strip():
            return
        self.cancel()
        words = " ".join(text.casefold().split()).rstrip(" .!…")
        goodbye = _GOODBYE.search(words) is not None
        if role == "user":
            self._heard = True
            self._speaking = False
            # A returned farewell can complete the exchange. A new question
            # or correction cancels it. The recipient alone cannot arm it.
            self._signed_off = self._signed_off and (
                goodbye or words in ("merci", "merci beaucoup", "thanks", "thank you")
            )
        else:
            self._signed_off = self._heard and goodbye
        if self._signed_off and not self._speaking:
            self._timer = asyncio.get_running_loop().call_later(_GOODBYE_GRACE, self._finish)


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
