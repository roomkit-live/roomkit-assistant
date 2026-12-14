"""Ask GPT-Live to review a possible spoken recipe that bypassed its backend."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from roomkit_assistant.cards.tools import CardCommand

logger = logging.getLogger(__name__)

_GRACE_SECONDS = 0.6
# A measured quantity followed by a list can be a recipe. It is only a reason
# to ask the live model to check its intent, never evidence for a tool call.
_AMOUNT = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:[mk]?g|[mcd]?l|oz|tsp|tbsp|cups?|(?:kilo)?gram\w{0,3}|"
    r"(?:milli)?lit(?:er|re)s?)\b",
    re.IGNORECASE,
)
_REMINDER = (
    "Check the current exchange only. You have a recipe card backend and have not delegated "
    "this turn. If the user asked for a recipe and you started giving it aloud, delegate it "
    "once now, preserving the dish, servings and any quantities already given. Wait for the "
    "result. If this is not a recipe request, take no action. Never repeat this notice aloud."
)


class RecipeFollowUp:
    """Watch the beginning of a reply. Users can interrupt before the final transcript."""

    def __init__(self, engine: Any, provider: Any) -> None:
        self._engine = engine
        self._pending: asyncio.Task | None = None
        self._listening = False
        self._reply: str | None = None
        provider.on_speech_start(self._start)
        provider.on_response_start(self._responding)
        provider.on_delegation(self._delegated)
        provider.on_transcription(self._transcript)

    def _reset(self) -> None:
        self._listening = False
        self._reply = None
        if self._pending is not None:
            self._pending.cancel()
            self._pending = None

    def _start(self, session: Any) -> None:
        self._reset()
        self._listening = True

    def _delegated(self, session: Any, delegation_id: str, target: str) -> None:
        self._reset()

    def _responding(self, session: Any) -> None:
        if self._listening:
            self._reply = ""

    def _transcript(self, session: Any, text: str, role: str, final: bool) -> None:
        if role != "assistant" or self._reply is None:
            return
        # Partials are deltas. A final contains the entire turn again.
        prefix = (text if final else self._reply + text)[:512]
        amount = _AMOUNT.search(prefix)
        if amount and len(re.findall(r"[,،、;\n](?!\d)", prefix[amount.end() :])) >= 2:
            self._reset()
            self._pending = self._engine._create_owned_task(
                self._remind(session), name="recipe_follow_up"
            )
        elif final or len(prefix) == 512:
            self._reset()
        else:
            self._reply = prefix

    async def _remind(self, session: Any) -> None:
        await asyncio.sleep(_GRACE_SECONDS)
        engine = self._engine
        if (
            session is not engine._session
            or not engine._cards_allowed()
            or not engine._private_session_tool("manage_recipe")
            or engine.card_control is None
        ):
            return
        try:
            state = engine.card_control(CardCommand("recipe", "status"))
            if state["display"] != "missing":
                return
            await engine._channel.inject_text(session, _REMINDER, role="system")
            logger.info("Requested a review of a spoken ingredient list without delegation")
        except Exception:
            logger.debug("Recipe reminder unavailable", exc_info=True)
