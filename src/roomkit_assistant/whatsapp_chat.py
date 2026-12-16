"""Opt-in replies to the linked account's own WhatsApp notes."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import re
from collections import deque
from functools import cache
from typing import Any

from roomkit.models import InboundMessage, InboundResult, TextContent
from roomkit.providers.ai import AIContext, AIMessage
from roomkit.sources import SourceStatus

from roomkit_assistant import phone_tools, whatsapp_search
from roomkit_assistant.providers import (
    create_ai_provider,
    has_own_llm,
    llm_settings,
    tools_enabled,
)
from roomkit_assistant.settings import load_setting, load_settings
from roomkit_assistant.text_chat import text_chat_unavailable
from roomkit_assistant.whatsapp_interactions import Choice, Reaction, Turn

SETTING = "whatsapp_self_chat_account"
UPDATE = "Update roomkit-providers to use WhatsApp self-chat."
RELINK = "The linked account changed. Enable self-chat again for the current account."
FAILED = "Self-chat stopped. Check the link and close Settings to retry."


def account_key(device: Any) -> str:
    """Bind consent to one account without copying the number into QSettings."""
    account = getattr(device, "account", None)
    if not isinstance(account, str) or not re.fullmatch(r"[1-9][0-9]{1,14}", account):
        return ""
    return hashlib.sha256(account.encode("ascii")).hexdigest()


def source_type() -> Any:
    """Older providers cannot authenticate a note to self."""
    try:
        from roomkit_providers.whatsapp.personal import WhatsAppPersonalSourceProvider

        options = inspect.signature(WhatsAppPersonalSourceProvider).parameters
        if {"live_only", "self_chat"} <= options.keys():
            return WhatsAppPersonalSourceProvider
    except (ImportError, OSError, TypeError, ValueError):
        pass
    return None


async def _answer(
    settings: dict, messages: list[AIMessage], turn: Turn
) -> str | Choice | Reaction:
    """Use Text chat's model and personality with isolated channel controls."""
    from roomkit_assistant.engine_audio import resolve_attitude
    from roomkit_assistant.engine_vc_helpers import reasoning_options, start_local_llm
    from roomkit_assistant.session_prompt import compose_attitude_prompt

    role = "text" if has_own_llm(settings, "text") else "conversation"
    host_settings = settings
    settings = llm_settings(settings, "text")
    name = settings.get("vc_llm_provider", "anthropic")
    prompt = compose_attitude_prompt(settings.get("system_prompt", ""), resolve_attitude(settings))
    provider = create_ai_provider(name, settings, role=role)
    try:
        async with asyncio.timeout(120):
            await start_local_llm(provider, lambda _: None)
            context = AIContext(
                system_prompt=prompt
                + (
                    "\n\nYou are RoomKit Assistant in the user's private WhatsApp self-chat. "
                    "Reply briefly in the user's language. "
                    "Only this text conversation is available. "
                    "You cannot access desktop conversations, files, contacts or other chats. "
                    "Only use the tools explicitly offered in this conversation."
                ),
                messages=messages,
                **reasoning_options(settings, name),
            )
            controls = tools_enabled(settings, name)
            web = whatsapp_search.configured(host_settings) if controls else None
            return await turn.generate(provider, context, controls=controls, web=web)
    finally:
        async with asyncio.timeout(5):
            await provider.close()


class _SelfChat:
    """One account, one serial source callback and one fixed reply address."""

    def __init__(self, device: Any, source: Any) -> None:
        self.device = device
        self.grant = account_key(device)
        self.recipient = f"+{device.account}"
        self.source = source
        self.history: deque[AIMessage] = deque(maxlen=12)
        self.seen: deque[str] = deque(maxlen=256)
        self.pending: tuple[str, Choice] | None = None
        self.problem = ""
        self.closed = False

    def allowed(self) -> bool:
        if self.closed or not self.grant or load_setting(SETTING) != self.grant:
            return False
        # Read the marker again. A saved link can be removed or replaced while
        # the model is answering. Never take a destination from a message.
        try:
            return account_key(phone_tools.whatsapp_device()) == self.grant
        except phone_tools.PhoneSetupError:
            return False

    async def receive(self, message: InboundMessage) -> InboundResult:
        meta = message.metadata
        mid = message.provider_message_id
        # The native provider checks both the sender and the destination against
        # the linked PN/LID and excludes messages originating on this device.
        if (
            meta.get("is_from_me") is not True
            or meta.get("is_group") is not False
            or meta.get("is_offline") is not False
            or meta.get("group_jid")
            or message.sender_id != self.recipient
            or not isinstance(message.content, TextContent)
            or not message.content.body.strip()
            or not mid
            or mid in self.seen
            or not self.allowed()
        ):
            return InboundResult()
        selection = "poll_id" in meta or "button_message_id" in meta or "callback_data" in meta
        if selection:
            if self.pending is None:
                return InboundResult()
            sent_id, choice = self.pending
            if not choice.accepts(sent_id, message.content.body, meta):
                return InboundResult()
        self.seen.append(mid)
        self.pending = None
        try:
            settings = load_settings()
            if text_chat_unavailable(settings):
                self.problem = "Configure a model in Conversation → Text chat."
                return InboundResult()
            question = AIMessage(role="user", content=message.content.body)
            turn = Turn(self.source, self.recipient, None if selection else mid, self.allowed)
            async with turn.activity.show() as pause_typing:
                answer = await _answer(settings, [*self.history, question], turn)
                await pause_typing()
                if not self.allowed():
                    return InboundResult()
                if isinstance(answer, Choice):
                    body = answer.transcript
                    if answer.poll:
                        result = await self.source.send_self_poll(answer.question, answer.choices)
                    else:
                        result = await self.source.send_rich(self.recipient, answer.card())
                elif isinstance(answer, Reaction):
                    body = answer.emoji
                    result = answer.receipt
                else:
                    body = answer
                    result = await self.source.send_text(self.recipient, body)
            if not result.success or not result.provider_message_id:
                self.problem = "Reply unconfirmed. Check WhatsApp before trying again."
                return InboundResult()
            self.seen.append(result.provider_message_id)
            if isinstance(answer, Choice) and answer.choices:
                self.pending = (result.provider_message_id, answer)
            self.history.extend((question, AIMessage(role="assistant", content=body)))
            self.problem = ""
        except Exception:
            # SDK and model exceptions may include personal messages or keys.
            self.problem = "Could not reply. Check the Text chat model and WhatsApp link."
        return InboundResult()


class WhatsAppChat:
    """The app owns the listener even while no desktop conversation is open."""

    def __init__(self) -> None:
        self._running = False
        self._session: _SelfChat | None = None
        self._listener: asyncio.Task[None] | None = None
        self._changes: set[asyncio.Task[None]] = set()
        self._lock = asyncio.Lock()
        self.problem = ""

    def shared_device(self, device: Any) -> Any:
        # Voice, contact search and approved sends borrow the source's connection.
        session = self._session
        if (
            session
            and session.device.directory == device.directory
            and session.grant == account_key(device)
        ):
            return session.device
        return device

    @property
    def connected(self) -> bool:
        return self._session is not None and self._session.source.status == SourceStatus.CONNECTED

    @property
    def status(self) -> str:
        if self.problem:
            return self.problem
        if session := self._session:
            if self.connected:
                return session.problem or "Listening for new notes to yourself."
            return "Connecting to WhatsApp…"
        return ""

    def start(self) -> None:
        self._running = True
        self.apply()

    def apply(self) -> None:
        if not self._running:
            return
        grant = load_setting(SETTING)
        if self._session and self._session.grant != grant:
            self._session.closed = True
        if not grant and not self._session:
            self.problem = ""
            return
        task = asyncio.ensure_future(self._sync())
        self._changes.add(task)
        task.add_done_callback(self._changes.discard)

    async def _sync(self) -> None:
        async with self._lock:
            grant = load_setting(SETTING) if self._running else ""
            session = self._session
            if session and not session.closed and session.grant == grant and session.allowed():
                return
            if session:
                session.closed = True
                await session.source.stop()
                if self._listener:
                    await self._listener
            self.problem = ""
            if not self._running or not grant or load_setting(SETTING) != grant:
                return
            factory = source_type()
            if factory is None:
                self.problem = UPDATE
                return
            try:
                device = phone_tools.whatsapp_device()
                if account_key(device) != grant:
                    self.problem = RELINK
                    return
                if text_chat_unavailable(load_settings()):
                    self.problem = "Configure a model in Conversation → Text chat."
                    return
                source = factory(device, groups=False, live_only=True, self_chat=True)
                self._session = _SelfChat(device, source)
                self._listener = asyncio.create_task(self._listen(self._session))
            except Exception:
                self.problem = FAILED

    async def _listen(self, session: _SelfChat) -> None:
        try:
            if not session.closed:
                await session.source.start(session.receive)
        except Exception:
            self.problem = FAILED
        finally:
            session.closed = True
            self._session = None
            self._listener = None

    async def stop(self) -> None:
        self._running = False
        if self._session:
            self._session.closed = True
        await asyncio.gather(*self._changes, return_exceptions=True)
        await self._sync()


@cache
def chat_service() -> WhatsAppChat:
    return WhatsAppChat()
