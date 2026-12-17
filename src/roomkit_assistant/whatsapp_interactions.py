"""Presentation and optional web search for a private WhatsApp conversation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache, cached_property
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from roomkit.models import InboundMessage, ProviderResult, RichContent
from roomkit.providers.ai import AIContext, AIResponse, AITool

from roomkit_assistant.web_tools import WebTools
from roomkit_assistant.whatsapp_access import OwnerChat, PrivateChat
from roomkit_assistant.whatsapp_activity import Activity
from roomkit_assistant.whatsapp_search import SEARCH, finish_search, search_prompt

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


def _question_tool(name: str, description: str, count: int, length: int) -> AITool:
    return AITool(
        name=name,
        description=description,
        parameters={
            "type": "object",
            "properties": {
                "question": {"type": "string", "maxLength": 255},
                "choices": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": length},
                    "minItems": 2,
                    "maxItems": count,
                },
            },
            "required": ["question", "choices"],
            "additionalProperties": False,
        },
    )


_ASK = _question_tool(
    "whatsapp_ask_choice", "Ask a question with two or three short reply buttons.", 3, 20
)
_POLL = _question_tool(
    "whatsapp_poll", "Send a single-choice poll only when the user requests a poll.", 6, 100
)
_LINKS = AITool(
    name="whatsapp_share_links",
    description=(
        "Share web links as buttons on a WhatsApp card. Optionally add short reply choices. "
        "Use at most three buttons total. Only the user can open a link."
    ),
    parameters={
        "type": "object",
        "properties": {
            "body": {"type": "string", "maxLength": 1024},
            "links": {
                "type": "array",
                "minItems": 1,
                "maxItems": 3,
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "maxLength": 20},
                        "url": {"type": "string", "maxLength": 2048},
                    },
                    "required": ["text", "url"],
                    "additionalProperties": False,
                },
            },
            "choices": {
                "type": "array",
                "maxItems": 2,
                "items": {"type": "string", "maxLength": 20},
            },
        },
        "required": ["body", "links"],
        "additionalProperties": False,
    },
)


@cache
def instructions() -> str:
    from roomkit.skills.parser import parse_skill

    return parse_skill(Path(__file__).parent / "channel_skills" / "whatsapp-chat").instructions


def _label(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value.strip()) <= 20
        or len(value.strip().splitlines()) != 1
    ):
        raise ValueError("Invalid button label")
    return value.strip()


def web_url(url: object) -> str:
    if (
        not isinstance(url, str)
        or len(url.encode()) > 2048
        or any(c.isspace() or not c.isprintable() or c == "\\" for c in url)
    ):
        raise ValueError("Invalid URL")
    parsed = urlsplit(url)
    if (
        parsed.scheme not in ("https", "http")
        or not parsed.hostname
        or parsed.username is not None
    ):
        raise ValueError("Expected a web address without credentials")
    _ = parsed.port  # Raises ValueError for invalid ports.
    return url


def _link(item: Any) -> tuple[str, str]:
    if not isinstance(item, dict) or set(item) != {"text", "url"}:
        raise ValueError("Invalid link button")
    return _label(item["text"]), web_url(item["url"])


@dataclass(frozen=True)
class Choice:
    question: str
    choices: list[str]
    poll: bool
    links: tuple[tuple[str, str], ...] = ()

    @property
    def transcript(self) -> str:
        lines = [self.question, *(f"• {label}" for label in self.choices)]
        lines.extend(f"• {label} — {url}" for label, url in self.links)
        return "\n".join(lines)

    def card(self) -> RichContent:
        buttons = [
            {"text": label, "callback_data": str(index)}
            for index, label in enumerate(self.choices)
        ]
        buttons.extend({"text": label, "url": url} for label, url in self.links)
        return RichContent(body=self.question, buttons=buttons)

    @classmethod
    def with_links(cls, args: dict) -> Choice:
        body, links, labels = args.get("body"), args.get("links"), args.get("choices", [])
        if (
            set(args) - {"body", "links", "choices"}
            or not isinstance(body, str)
            or not 1 <= len(body.strip()) <= 1024
            or not isinstance(links, list)
            or not links
            or not isinstance(labels, list)
            or len(links) + len(labels) > 3
        ):
            raise ValueError("Invalid link card")
        choices = [_label(label) for label in labels]
        targets = tuple(_link(item) for item in links)
        titles = choices + [text for text, _ in targets]
        if len({title.casefold() for title in titles}) != len(titles) or len(
            {url for _, url in targets}
        ) != len(targets):
            raise ValueError("Duplicate button")
        return cls(body.strip(), choices, False, targets)

    def accepts(self, sent_id: str, label: str, metadata: dict) -> bool:
        if label not in self.choices:
            return False
        if self.poll:
            return (
                metadata.get("poll_id") == sent_id
                and "button_message_id" not in metadata
                and "callback_data" not in metadata
            )
        return (
            "poll_id" not in metadata
            and metadata.get("button_message_id") == sent_id
            and metadata.get("callback_data") == str(self.choices.index(label))
        )

    @classmethod
    def parse(cls, args: dict, *, poll: bool) -> Choice:
        count, length = (6, 100) if poll else (3, 20)
        question, labels = args.get("question"), args.get("choices")
        if (
            set(args) != {"question", "choices"}
            or not isinstance(question, str)
            or not 1 <= len(question.strip()) <= 255
            or not isinstance(labels, list)
            or not 2 <= len(labels) <= count
            or not all(
                isinstance(item, str) and 1 <= len(item.strip()) <= length for item in labels
            )
        ):
            raise ValueError("Invalid question")
        choices = [label.strip() if poll else _label(label) for label in labels]
        if len({label.casefold() for label in choices}) != len(choices):
            raise ValueError("Duplicate choices")
        return cls(question.strip(), choices, poll)


@dataclass(frozen=True)
class Reaction:
    emoji: str
    receipt: ProviderResult


def _text(content: str) -> str:
    body = content.strip()
    if not body:
        raise ValueError("Expected a WhatsApp reply")
    return body if len(body) <= 4096 else body[:4095] + "…"


def _sourced(content: str, urls: list[str], *, buttons: bool) -> str | Choice:
    """Use only web addresses returned by the configured search backend."""
    body = _text(content)
    links: list[tuple[str, str]] = []
    for url in dict.fromkeys(urls):
        try:
            host = (urlsplit(url).hostname or "").removeprefix("www.")
            label = f"{len(links) + 1} · {host}" if len(host) <= 16 else f"Source {len(links) + 1}"
            links.append(_link({"text": label, "url": url}))
        except ValueError:
            continue
        if len(links) == 3:
            break
    if not links:
        return body
    if buttons and len(body) <= 1024:
        return Choice(body, [], False, tuple(links))
    for _, url in links:
        if url not in body and len(body) + len(url) + 1 <= 4096:
            body += "\n" + url
    return body


@dataclass
class Turn:
    source: Any
    recipient: str
    note_id: str | None
    allowed: Callable[[], bool]
    owner_chat: OwnerChat | None = None
    guest_chat: PrivateChat | None = None
    owner_message: InboundMessage | None = None
    spoken: bool = False

    @property
    def private_chat(self) -> PrivateChat | None:
        return self.guest_chat or self.owner_chat

    @cached_property
    def activity(self) -> Activity:
        return Activity(
            self.source,
            self.recipient,
            self.note_id if self.private_chat is None else None,
            self.allowed,
            typing_enabled=self.private_chat.typing if self.private_chat else True,
            private_message=(
                self.owner_message
                if self.owner_chat and self.owner_chat.thinking_reaction and not self.guest_chat
                else None
            ),
        )

    async def generate(
        self,
        provider: Any,
        context: AIContext,
        *,
        controls: bool = True,
        web: WebTools | None = None,
    ) -> str | Choice | Reaction:
        # This channel has no access to Assistant's tool registry. The model
        # cannot choose an account, recipient, message ID or executable action.
        search = controls and web is not None
        if self.guest_chat:
            search = search and self.guest_chat.web_search
            controls = False
        tools = []
        if (
            controls
            and self.activity.note_id
            and callable(getattr(self.source, "react_to_self", None))
        ):
            tools.append(_REACT)
        if controls and callable(getattr(self.source, "send_rich", None)):
            tools.extend((_ASK, _LINKS))
        if (
            controls
            and self.owner_chat is None
            and callable(getattr(self.source, "send_self_poll", None))
        ):
            tools.append(_POLL)
        if search:
            tools.append(SEARCH)
            context.system_prompt = (context.system_prompt or "") + search_prompt()
        else:
            context.system_prompt = (
                context.system_prompt or ""
            ) + "\nWeb search is unavailable. Do not claim to have searched."
        if tools and not self.guest_chat:
            context.system_prompt = f"{context.system_prompt}\n\n{instructions()}"
            if self.owner_chat:
                context.system_prompt += (
                    "\nYou cannot choose reactions or native polls in this direct chat. "
                    "Use text or the offered reply buttons instead."
                )
        context.tools = tools
        for _ in range(2):
            if not self.allowed():
                raise RuntimeError("Private chat ended")
            response: AIResponse = await provider.generate(context)
            if not response.tool_calls:
                return _text(response.content)
            if (
                web is not None
                and SEARCH in context.tools
                and response.tool_calls[0].name == SEARCH.name
            ):
                body, urls = await finish_search(web, provider, context, response, self.allowed)
                return _sourced(body, urls, buttons=_LINKS in context.tools)
            if len(response.tool_calls) != 1 or not self.allowed():
                raise ValueError("Expected one channel action")
            action = response.tool_calls[0]
            args = action.arguments
            if action.name == _ASK.name and _ASK in context.tools:
                return Choice.parse(args, poll=False)
            if action.name == _LINKS.name and _LINKS in context.tools:
                return Choice.with_links(args)
            if action.name == _POLL.name and _POLL in context.tools:
                return Choice.parse(args, poll=True)
            if action.name != _REACT.name or _REACT not in context.tools:
                raise ValueError("Unknown channel action")
            emoji, reply = args.get("emoji"), args.get("reply", "")
            if (
                set(args) - {"emoji", "reply"}
                or emoji not in _REACTIONS
                or not isinstance(reply, str)
            ):
                raise ValueError("Invalid reaction")
            receipt = await self.activity.choose(emoji)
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
