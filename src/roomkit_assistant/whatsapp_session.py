"""Route incoming messages and maintain one linked account’s live conversation state."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from typing import Any

from roomkit.models import InboundMessage, InboundResult, TextContent
from roomkit.providers.ai import AIMessage

from roomkit_assistant import (
    phone_tools,
    whatsapp_agents,
    whatsapp_calls,
    whatsapp_groups,
    whatsapp_guests,
    whatsapp_media,
    whatsapp_memory,
    whatsapp_replies,
    whatsapp_voice,
)
from roomkit_assistant.settings import load_settings
from roomkit_assistant.whatsapp_access import (
    OwnerCheck,
    account_key,
)
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.whatsapp_activity import mark_read
from roomkit_assistant.whatsapp_interactions import Choice, Reaction, Turn
from roomkit_assistant.whatsapp_permissions import Permissions


class ChatSession:
    """A single linked account. Each authorized conversation has its own inbox."""

    def __init__(
        self,
        device: Any,
        source: Any,
        permissions: Permissions,
        profiles: dict[str, whatsapp_groups.Profile],
        slot: Slot,
        requests: whatsapp_guests.Requests,
        text_unavailable: Callable[[dict], str],
    ) -> None:
        self.text_unavailable = text_unavailable
        self.slot = slot
        self.device = device
        self.grant = account_key(device)
        self.recipient = f"+{device.account}"
        self.source = source
        owner = permissions.owner_chat
        mode = permissions.memory_for(owner.agent_id).owner if owner else "inherit"
        self._remember = bool(owner and owner.remember and mode == "inherit")
        exchanges = whatsapp_memory.EXCHANGES if owner else 6
        if mode == "off":
            exchanges = 0
        self.history: deque[AIMessage] = deque(maxlen=2 * exchanges)
        self._photo_target: whatsapp_media.PhotoTarget | None = None
        self._speaker = whatsapp_voice.Speaker()
        self._memory: whatsapp_memory.Memory | None = None
        self.memory_problem = ""
        self._memory_blocked = False
        self.generation = 0
        self.owner_lock = asyncio.Lock()
        self.call: whatsapp_calls.Call | None = None
        self.calls_ready = False
        self.call_problem = ""
        self.seen: deque[str] = deque(maxlen=256)
        self.pending: tuple[str, Choice] | None = None
        self.problem = ""
        self.closed = False
        self.permissions = permissions
        self.personal = permissions.personal == self.grant
        self.check: OwnerCheck | None = None
        self.welcome_task: asyncio.Task[None] | None = None
        self.notes = whatsapp_groups.Inbox(self._note)
        self.media_lock = asyncio.Lock()
        self.guests = (
            whatsapp_guests.GuestChats(
                permissions.access,
                permissions.guests,
                requests,
                source,
                self.allowed,
                whatsapp_replies.answer,
                self.media_lock,
                permissions.memory_for,
            )
            if permissions.access and permissions.guests
            else None
        )
        self.groups = {
            key: whatsapp_groups.GroupRoom(
                key,
                profile,
                source,
                self.allowed,
                self.media_lock,
                owner=permissions.access.owner if permissions.access else None,
                memory=permissions.memory_for(profile.agent_id),
            )
            for key, profile in profiles.items()
        }

    def allowed(self) -> bool:
        if self.closed or not self.grant or Permissions.read(self.slot) != self.permissions:
            return False
        # Read the marker again. A saved link can be removed or replaced while
        # the model is answering. A grant is valid only on the original device.
        try:
            return account_key(self.slot.device()) == self.grant
        except phone_tools.PhoneSetupError:
            return False

    async def receive(self, message: InboundMessage) -> InboundResult:
        if self.closed:
            return InboundResult()
        if (
            self.check
            and isinstance(message.content, TextContent)
            and (self.check.receive(message) or self.check.contains_code(message.content.body))
        ):
            # Keep a code accidentally pasted in a group or self-chat out of AI history.
            return InboundResult()
        if message.metadata.get("is_group") is True:
            key = whatsapp_groups.group_key(message.metadata.get("group_jid"))
            if room := self.groups.get(key):
                room.receive(message, account_sender=self.recipient)
        elif self.guests and (self.check or self.guests.consume(message)):
            return InboundResult()
        elif not self.groups and not self.owner_lock.locked():
            return await self._note(message)
        elif self._private_recipient(message):
            # Keep unauthorized traffic out of the queue and recheck on dequeue.
            self.notes.submit(message)
        return InboundResult()

    def _private_recipient(self, message: InboundMessage) -> str:
        meta = message.metadata
        if (
            meta.get("is_group") is not False
            or meta.get("is_offline") is not False
            or meta.get("group_jid")
            or "group_media" in meta
            or not isinstance(message.content, TextContent)
            or not message.provider_message_id
            or message.provider_message_id in self.seen
        ):
            return ""
        text = message.content.body.strip()
        if "private_media" in meta:
            chat = self.permissions.owner_chat
            kind = meta["private_media"]
            if (
                not chat
                or self.personal
                or "callback_data" in meta
                or "button_message_id" in meta
                or not chat.accepts_media(kind, text)
            ):
                return ""
        elif not text:
            return ""
        if self.personal:
            # The provider verifies both ends of a self-note and excludes local sends.
            if meta.get("is_from_me") is True and message.sender_id == self.recipient:
                return self.recipient
        elif self.permissions.owner_chat and self.permissions.access:
            if self.check or "poll_id" in meta or len(message.content.body) > 4096:
                return ""
            return self.permissions.access.private_recipient(message)
        return ""

    async def restore(self) -> None:
        chat = self.permissions.owner_chat
        if not chat or not self._remember or not self.allowed():
            return
        generation = self.generation
        try:
            memory = whatsapp_memory.Memory(self.slot, chat)
            history, target = await asyncio.to_thread(memory.read)
        except Exception:
            # Never overwrite unreadable history with a new or partial session.
            if generation == self.generation:
                self._memory_blocked = True
                self.memory_problem = whatsapp_memory.UNAVAILABLE
            return
        if self.allowed() and generation == self.generation:
            self.history.extend(history)
            self._photo_target = target
            self._memory = memory

    def forget(self) -> None:
        self.generation += 1
        self.history.clear()
        self.notes.clear_pending()
        self.pending = None
        self._photo_target = None
        self._memory_blocked = False
        self.memory_problem = ""

    async def close(self) -> None:
        self.closed = True
        inboxes = [self.notes, *(room.inbox for room in self.groups.values())]
        if self.guests:
            inboxes.extend(self.guests.inboxes.values())
        tasks = [inbox.task for inbox in inboxes if inbox.task and not inbox.task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.forget()
        self._memory = None
        await self._speaker.close()
        if self.guests:
            await self.guests.speaker.close()

    async def _save_history(self, generation: int) -> None:
        chat = self.permissions.owner_chat
        if not chat or not self._remember or self._memory_blocked:
            return

        def active() -> bool:
            return generation == self.generation and self.allowed()

        try:
            if self._memory is None:
                self._memory = whatsapp_memory.Memory(self.slot, chat)
            await self._memory.save(self.history, self._photo_target, active)
            self.memory_problem = ""
        except Exception:
            if active():
                self.memory_problem = whatsapp_memory.WRITE_FAILED

    async def save_call_history(self, generation: int) -> None:
        if not any(isinstance(m.content, list) for m in self.history):
            self._photo_target = None
        await self._save_history(generation)

    async def _note(self, message: InboundMessage) -> InboundResult:
        # A queued note may already be waiting on the call when memory is cleared.
        generation = self.generation
        async with self.owner_lock:
            if generation != self.generation:
                return InboundResult()
            return await self._respond(message)

    async def _respond(self, message: InboundMessage) -> InboundResult:
        meta = message.metadata
        mid = message.provider_message_id
        recipient = self._private_recipient(message)
        if (
            not recipient
            or not mid
            or not isinstance(message.content, TextContent)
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
        generation = self.generation

        def active() -> bool:
            return generation == self.generation and self.allowed()

        try:
            settings = load_settings()
            chat = self.permissions.owner_chat
            if chat:
                settings, chat = whatsapp_agents.private(settings, chat)
            if reason := self.text_unavailable(settings):
                self.problem = (
                    reason
                    if settings.get("_text_agent_id")
                    else "Configure a model in Conversation → Text chat."
                )
                return InboundResult()
            if self.permissions.owner_chat:
                await mark_read(self.source, message)
            text = message.content.body
            turn = Turn(
                self.source,
                recipient,
                None if selection else mid,
                active,
                owner_chat=chat,
                owner_message=message if self.permissions.owner_chat and not selection else None,
            )
            async with turn.activity.show() as pause_typing:
                photo = None
                if "private_media" in meta:
                    try:
                        async with asyncio.timeout(120), self.media_lock:
                            text, photo = await whatsapp_media.prepare(
                                settings, self.source, message, active, private=True
                            )
                    except TimeoutError:
                        self.problem = "WhatsApp media processing timed out."
                        return InboundResult()
                    if not active() or not text:
                        return InboundResult()
                mode, question = whatsapp_voice.request(
                    chat, "" if selection else text, voice=meta.get("private_media") == "voice"
                )
                if not selection:
                    text = question
                turn.spoken = mode != "text" and whatsapp_voice.supported(self.source)
                current = whatsapp_media.question(text, photo)
                target = None
                if photo or self._photo_target is not None:
                    target = whatsapp_media.photo_target(settings)
                    keep = whatsapp_media.OWNER_PHOTOS - int(photo is not None)
                    history = whatsapp_media.private_history(
                        self.history, keep=keep if self._photo_target == target else 0
                    )
                else:
                    history = list(self.history)
                answer = await whatsapp_replies.answer(settings, [*history, current], turn)
                note = None
                warning = ""
                if isinstance(answer, (str, Choice)):
                    note, warning = await self._speaker.prepare(turn, settings, answer, mode)
                await pause_typing()
                if not active():
                    return InboundResult()
                if isinstance(answer, Reaction):
                    result = answer.receipt
                    delivery = whatsapp_voice.Delivery(
                        answer.emoji, (result.provider_message_id or "") if result.success else ""
                    )
                elif isinstance(answer, Choice) and answer.poll:
                    if not self.personal:
                        return InboundResult()
                    result = await self.source.send_self_poll(answer.question, answer.choices)
                    delivery = whatsapp_voice.Delivery(
                        answer.transcript,
                        (result.provider_message_id or "") if result.success else "",
                        card=True,
                    )
                else:
                    delivery = await whatsapp_voice.deliver(turn, answer, note, warning)
            if not active():
                return InboundResult()
            if not delivery.message_id:
                self.problem = (
                    delivery.warning or "Reply unconfirmed. Check WhatsApp before trying again."
                )
                return InboundResult()
            if delivery.voice_id:
                self.seen.append(delivery.voice_id)
            self.seen.append(delivery.message_id)
            if delivery.card and isinstance(answer, Choice) and answer.choices:
                self.pending = (delivery.message_id, answer)
            # Only an acknowledged exchange can evict earlier photos.
            self.history.clear()
            self.history.extend(
                (*history, current, AIMessage(role="assistant", content=delivery.body))
            )
            self._photo_target = (
                target if any(isinstance(m.content, list) for m in self.history) else None
            )
            self.problem = delivery.warning
            await self._save_history(generation)
        except whatsapp_agents.UnavailableError:
            self.problem = whatsapp_agents.MISSING
        except whatsapp_media.MediaError as exc:
            self.problem = str(exc)
        except Exception:
            # SDK and model exceptions may include personal messages or keys.
            self.problem = "Could not reply. Check the Text chat model and WhatsApp link."
        return InboundResult()
