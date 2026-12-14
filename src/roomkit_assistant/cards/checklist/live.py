"""Give GPT-Live one chance to recover a spoken promise it never delegated."""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from typing import Any

from roomkit_assistant.cards.tools import CardCommand

logger = logging.getLogger(__name__)

# A delegation can arrive after the final transcript in a full-duplex session.
_GRACE_SECONDS = 0.8
_REMINDER = (
    "For the exchange immediately before this notice only, no checklist request was "
    "delegated. If you just promised to check or uncheck a specific item at the user's "
    "explicit request, delegate that request once now and wait for the result. "
    "Otherwise take no action and stay silent. Do not read this notice aloud."
)


def _words(text: str) -> str:
    """Compare whole words across punctuation and typography differences."""
    words = re.findall(r"\w+", unicodedata.normalize("NFC", text).casefold())
    return f" {' '.join(words)} "


class ChecklistFollowUp:
    """Observe one provider. A transcript match alone can never change a tick."""

    def __init__(self, engine: Any, provider: Any) -> None:
        self._engine = engine
        self._pending: asyncio.Task | None = None
        self._listening = False
        self._mentioned: set[tuple[str, bool]] = set()
        provider.on_speech_start(self._start)
        provider.on_delegation(self._delegated)
        provider.on_transcription(self._transcript)

    def _reset(self, *, listening: bool) -> None:
        self._listening = listening
        self._mentioned.clear()
        if self._pending is not None:
            self._pending.cancel()
            self._pending = None

    def _start(self, session: Any) -> None:
        self._reset(listening=True)

    def _delegated(self, session: Any, delegation_id: str, target: str) -> None:
        # This can precede the user's final transcript.
        self._reset(listening=False)

    def _items(self, session: Any) -> set[tuple[str, bool]]:
        engine = self._engine
        if (
            session is not engine._session
            or not engine._cards_allowed()
            or engine.card_control is None
        ):
            return set()
        try:
            state = engine.card_control(CardCommand("checklist", "status"))
        except ValueError:
            return set()  # The conversation changed.
        if not state.get("visible"):
            return set()
        return {(_words(item["label"]), item["checked"]) for item in state.get("items", [])}

    def _transcript(self, session: Any, text: str, role: str, final: bool) -> None:
        if not final or not self._listening:
            return
        if role == "user":
            spoken = _words(text)
            self._mentioned = {
                item for item in self._items(session) if item[0].strip() and item[0] in spoken
            }
        elif role == "assistant" and self._mentioned:
            self._listening = False
            mentioned, self._mentioned = self._mentioned, set()
            reply = _words(text)
            # A short acknowledgement repeating a named item is a possible missed
            # handoff. The model still decides whether a change was requested.
            if len(reply.split()) > 16 or not any(name in reply for name, _ in mentioned):
                return
            self._pending = self._engine._create_owned_task(
                self._remind(session, mentioned), name="checklist_follow_up"
            )

    async def _remind(self, session: Any, mentioned: set[tuple[str, bool]]) -> None:
        await asyncio.sleep(_GRACE_SECONDS)
        try:
            if not mentioned <= self._items(session):
                return
            await self._engine._channel.inject_text(session, _REMINDER, role="system")
            logger.info("Requested a review of a checklist reply without delegation")
        except Exception:
            logger.debug("Checklist reminder unavailable", exc_info=True)
