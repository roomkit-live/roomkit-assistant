"""Presentation controls scoped to a single verified WhatsApp self-chat turn."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from roomkit.models import ProviderResult
from roomkit.providers.ai import AIContext, AIResponse, AITool

_REFRESH_SECONDS = 4.0
_REACTIONS = ("👀", "❤️", "👍")
_REACT = AITool(
    name="whatsapp_react",
    description=(
        "React to the current note. Use eyes to signal work before answering. "
        "A heart or thumbs-up can include a short reply or stand alone."
    ),
    parameters={
        "type": "object",
        "properties": {
            "emoji": {"type": "string", "enum": list(_REACTIONS)},
            "reply": {"type": "string", "description": "Optional reply. Leave empty for eyes."},
        },
        "required": ["emoji"],
        "additionalProperties": False,
    },
)
_ASK = AITool(
    name="whatsapp_ask_choice",
    description="Ask a single-choice question with tappable WhatsApp options and await a vote.",
    parameters={
        "type": "object",
        "properties": {
            "question": {"type": "string", "maxLength": 255},
            "choices": {
                "type": "array",
                "items": {"type": "string", "maxLength": 100},
                "minItems": 2,
                "maxItems": 6,
            },
        },
        "required": ["question", "choices"],
        "additionalProperties": False,
    },
)


@cache
def instructions() -> str:
    from roomkit.skills.parser import parse_skill

    return parse_skill(Path(__file__).parent / "channel_skills" / "whatsapp-chat").instructions


@dataclass(frozen=True)
class Choice:
    question: str
    choices: list[str]

    @property
    def transcript(self) -> str:
        return "\n".join([self.question, *(f"• {label}" for label in self.choices)])

    @classmethod
    def parse(cls, args: dict) -> Choice:
        question, labels = args.get("question"), args.get("choices")
        if (
            set(args) != {"question", "choices"}
            or not isinstance(question, str)
            or not 1 <= len(question.strip()) <= 255
            or not isinstance(labels, list)
            or not 2 <= len(labels) <= 6
            or not all(isinstance(item, str) and 1 <= len(item.strip()) <= 100 for item in labels)
        ):
            raise ValueError("Invalid question")
        choices = [label.strip() for label in labels]
        if len({label.casefold() for label in choices}) != len(choices):
            raise ValueError("Duplicate choices")
        return cls(question.strip(), choices)


@dataclass(frozen=True)
class Reaction:
    emoji: str
    receipt: ProviderResult


def _text(content: str) -> str:
    body = content.strip()
    if not body:
        raise ValueError("Expected a WhatsApp reply")
    return body if len(body) <= 4096 else body[:4095] + "…"


@dataclass
class Turn:
    source: Any
    recipient: str
    note_id: str | None
    allowed: Callable[[], bool]

    async def _typing(self, active: bool) -> None:
        try:
            async with asyncio.timeout(0.75):
                await self.source.send_typing(self.recipient, is_typing=active)
        except Exception:
            # A chat state is best effort and carries no reply or receipt.
            return

    @asynccontextmanager
    async def typing(self) -> AsyncIterator[None]:
        if not callable(getattr(self.source, "send_typing", None)):
            yield
            return

        async def refresh() -> None:
            while True:
                await asyncio.sleep(_REFRESH_SECONDS)
                if not self.allowed():
                    return
                await self._typing(True)

        timer = None
        try:
            await self._typing(True)
            timer = asyncio.create_task(refresh())
            yield
        finally:
            if timer:
                timer.cancel()
                await asyncio.gather(timer, return_exceptions=True)
            await self._typing(False)

    async def generate(
        self, provider: Any, context: AIContext, *, controls: bool = True
    ) -> str | Choice | Reaction:
        # This channel has no access to Assistant's tool registry. The model
        # cannot choose an account, recipient, message ID or executable action.
        tools = []
        if controls and self.note_id and callable(getattr(self.source, "react_to_self", None)):
            tools.append(_REACT)
        if controls and callable(getattr(self.source, "send_self_poll", None)):
            tools.append(_ASK)
        if tools:
            context.system_prompt = f"{context.system_prompt}\n\n{instructions()}"
        context.tools = tools
        for _ in range(2):
            if not self.allowed():
                raise RuntimeError("Self-chat ended")
            response: AIResponse = await provider.generate(context)
            if not response.tool_calls:
                return _text(response.content)
            if len(response.tool_calls) != 1 or not self.allowed():
                raise ValueError("Expected one channel action")
            action = response.tool_calls[0]
            args = action.arguments
            if action.name == _ASK.name and _ASK in context.tools:
                return Choice.parse(args)
            if action.name != _REACT.name or _REACT not in context.tools:
                raise ValueError("Unknown channel action")
            emoji, reply = args.get("emoji"), args.get("reply", "")
            if (
                set(args) - {"emoji", "reply"}
                or emoji not in _REACTIONS
                or not isinstance(reply, str)
            ):
                raise ValueError("Invalid reaction")
            try:
                async with asyncio.timeout(3):
                    receipt = await self.source.react_to_self(self.note_id, emoji)
            except Exception:
                receipt = None
            if reply.strip():
                return _text(reply)
            if emoji != "👀" and receipt and receipt.success and receipt.provider_message_id:
                return Reaction(emoji, receipt)
            # Eyes signal work. Continue the same question without offering a
            # second reaction. A failed acknowledgement also gets a text turn.
            context = context.model_copy(
                update={
                    "tools": [item for item in context.tools if item.name != _REACT.name],
                    "system_prompt": f"{context.system_prompt}\nAnswer the latest note now.",
                }
            )
        raise ValueError("Missing answer")
