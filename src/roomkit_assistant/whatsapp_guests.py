"""Local invitations and isolated guest chats for a dedicated WhatsApp account."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from PySide6.QtCore import QObject, Signal
from roomkit.models import InboundMessage, TextContent
from roomkit.providers.ai import AIMessage

from roomkit_assistant import whatsapp_agents, whatsapp_media, whatsapp_voice
from roomkit_assistant.agent_profiles import AgentMemory, WhatsAppAgentId
from roomkit_assistant.settings import load_settings
from roomkit_assistant.text_chat import text_chat_unavailable
from roomkit_assistant.whatsapp_access import (
    Access,
    ChatPermissions,
    Digest,
    Identity,
    PrivateChat,
    Sender,
)
from roomkit_assistant.whatsapp_activity import mark_read
from roomkit_assistant.whatsapp_groups import Inbox
from roomkit_assistant.whatsapp_interactions import Choice, Reaction, Turn

SETTING = "whatsapp_guests"
MAX_GUESTS = 64
_REQUEST_LIMIT = 32
_REQUEST_TTL = 3600
Answer = Callable[[dict, list[AIMessage], Turn], Awaitable[str | Choice | Reaction]]


def eligible(access: Access, identity: Identity) -> bool:
    return bool(
        access.owner
        and (identity.phone or identity.lid)
        and identity.phone != access.account
        and not access.owner.overlaps(identity)
    )


class GuestPermissions(ChatPermissions):
    """An override follows one complete approved identity, never a list position."""

    guest: Identity
    agent_id: WhatsAppAgentId | None = None  # None inherits the guest default.


class Guests(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    grant: Digest
    agent_id: WhatsAppAgentId = ""
    requests: bool = False
    notify_requests: bool = True
    approved: tuple[Identity, ...] = Field(default=(), max_length=MAX_GUESTS)
    name: str = Field(default="Assistant", min_length=1, max_length=40, pattern=r"^[^\r\n]+$")
    typing: bool = True
    permissions: tuple[GuestPermissions, ...] = Field(default=(), max_length=MAX_GUESTS)

    @property
    def calls_enabled(self) -> bool:
        return any(p.incoming_calls for p in self.permissions)

    @property
    def media_enabled(self) -> bool:
        return any(p.photos or p.voice_notes for p in self.permissions)

    def chat_for(self, guest: Identity) -> PrivateChat:
        if guest not in self.approved:
            raise ValueError("Guest not approved")
        options = next((p for p in self.permissions if p.guest == guest), None)
        return PrivateChat(
            name=self.name,
            typing=self.typing,
            agent_id=options.agent_id
            if options and options.agent_id is not None
            else self.agent_id,
            **(options.model_dump(exclude={"guest", "agent_id"}) if options else {}),
        )

    def match(self, sender: Sender) -> Identity | None:
        identity = Identity.from_sender(sender)
        matches = [guest for guest in self.approved if guest.overlaps(identity)]
        return matches[0] if len(matches) == 1 and matches[0].matches(sender) else None

    @classmethod
    def read(cls, raw: object, access: Access | None) -> Guests | None:
        if not access or not access.owner or not isinstance(raw, str) or raw == "{}":
            return None
        try:
            policy = cls.model_validate_json(raw)
        except ValidationError:
            return None
        if policy.grant != access.guest_grant or not (policy.requests or policy.approved):
            return None
        seen: set[str] = set()
        for identity in policy.approved:
            keys = {k for k in (identity.phone, identity.lid) if k}
            if not eligible(access, identity) or keys & seen:
                return None
            seen.update(keys)
        configured = {p.guest for p in policy.permissions}
        if len(configured) != len(policy.permissions) or not configured.issubset(policy.approved):
            return None
        return policy


class Requests(QObject):
    """Pending senders live in memory on one device. Never keep message bodies."""

    # Only pass the pending count and whether this arrival warrants an alert.
    # No WhatsApp address, name or message leaves the request list.
    changed = Signal(int, bool)

    def __init__(self) -> None:
        super().__init__()
        self._notify = False
        self._grant = ""
        self._waiting: dict[Identity, tuple[float, Sender, asyncio.TimerHandle]] = {}

    def sync(self, policy: Guests | None) -> None:
        grant = policy.grant if policy and policy.requests else ""
        if grant != self._grant or not grant:
            for key in list(self._waiting):
                self.dismiss(self._grant, key)
        self._grant = grant
        self._notify = bool(policy and policy.notify_requests)
        if policy:
            for identity in list(self._waiting):
                if any(identity.overlaps(guest) for guest in policy.approved):
                    self.dismiss(grant, identity)

    def pending(self, grant: str) -> dict[Identity, Sender]:
        if not grant or self._grant != grant:
            return {}
        now = time.monotonic()
        for key, (expires, _, _) in list(self._waiting.items()):
            if expires <= now:
                self.dismiss(grant, key)
        return {key: sender for key, (_, sender, _) in self._waiting.items()}

    def add(self, grant: str, sender: Sender) -> None:
        if not grant or self._grant != grant:
            return
        pending = self.pending(grant)
        identity = Identity.from_sender(sender)
        if len(pending) < _REQUEST_LIMIT and not any(identity.overlaps(k) for k in pending):
            # Release the full address even if nobody opens Settings again.
            timer = asyncio.get_running_loop().call_later(
                _REQUEST_TTL, self.dismiss, grant, identity
            )
            self._waiting[identity] = time.monotonic() + _REQUEST_TTL, sender, timer
            self.changed.emit(len(self._waiting), self._notify)

    def dismiss(self, grant: str, key: Identity) -> None:
        if not grant or self._grant != grant:
            return
        if entry := self._waiting.pop(key, None):
            entry[2].cancel()
            self.changed.emit(len(self._waiting), False)


class GuestInbox(Inbox):
    """Keep this person's live calls and text turns in order, in memory only."""

    def __init__(self, chats: GuestChats, guest: Identity) -> None:
        self.chats = chats
        self.guest = guest
        self.lock = asyncio.Lock()
        mode = chats.memory_for(chats.policy.chat_for(guest).agent_id).guests
        self.history: deque[AIMessage] = deque(maxlen=12 if mode == "session" else 0)
        self.seen: deque[str] = deque(maxlen=256)
        self.photo_target: whatsapp_media.PhotoTarget | None = None
        super().__init__(self.process)

    async def process(self, message: InboundMessage) -> None:
        chats = self.chats
        async with self.lock, chats.model_lock:
            sender = Sender.read(message)
            mid = message.provider_message_id
            if (
                not mid
                or mid in self.seen
                or not sender
                or chats.policy.match(sender) != self.guest
                or not isinstance(message.content, TextContent)
                or not chats.allowed()
            ):
                return
            self.seen.append(mid)
            settings = load_settings()
            try:
                settings, chat = whatsapp_agents.private(
                    settings, chats.policy.chat_for(self.guest)
                )
            except whatsapp_agents.UnavailableError:
                self.problem = whatsapp_agents.MISSING
                return
            if reason := text_chat_unavailable(settings):
                self.problem = reason
                return
            await mark_read(chats.source, message)
            turn = Turn(
                chats.source, self.guest.recipient(sender), None, chats.allowed, guest_chat=chat
            )
            try:
                async with turn.activity.show() as pause:
                    text = message.content.body
                    photo = None
                    if "private_media" in message.metadata:
                        if not chat.accepts_media(message.metadata["private_media"], text.strip()):
                            return
                        async with asyncio.timeout(120), chats.media_lock:
                            text, photo = await whatsapp_media.prepare(
                                settings, chats.source, message, chats.allowed, private=True
                            )
                    if not text or not chats.allowed():
                        return
                    mode, text = whatsapp_voice.request(
                        chat, text, voice=message.metadata.get("private_media") == "voice"
                    )
                    turn.spoken = mode != "text" and whatsapp_voice.supported(chats.source)
                    question = whatsapp_media.question(text, photo)
                    target = (
                        whatsapp_media.photo_target(settings)
                        if photo or self.photo_target
                        else None
                    )
                    keep = int(not photo and target == self.photo_target)
                    history = whatsapp_media.private_history(self.history, keep=keep)
                    answer = await chats.answer(settings, [*history, question], turn)
                    if not chats.allowed() or not isinstance(answer, str) or not answer.strip():
                        return
                    note, warning = await chats.speaker.prepare(turn, settings, answer, mode)
                    await pause()
                    delivery = await whatsapp_voice.deliver(turn, answer, note, warning)
            except whatsapp_media.MediaError as exc:
                self.problem = str(exc)
                return
            if not chats.allowed():
                return
            if not delivery.message_id:
                self.problem = (
                    delivery.warning or "Guest reply unconfirmed. Check WhatsApp before retrying."
                )
                return
            self.problem = delivery.warning
            self.seen.append(delivery.message_id)
            if delivery.voice_id:
                self.seen.append(delivery.voice_id)
            self.history.clear()
            self.history.extend(
                (*history, question, AIMessage(role="assistant", content=delivery.body))
            )
            self.photo_target = (
                target if any(isinstance(m.content, list) for m in self.history) else None
            )
            if photo and self.photo_target:
                chats.remember_photo(self)


class GuestChats:
    """One bounded inbox and history per guest, with no shared model context."""

    def __init__(
        self,
        access: Access,
        policy: Guests,
        requests: Requests,
        source: Any,
        allowed: Callable[[], bool],
        answer: Answer,
        media_lock: asyncio.Lock,
        memory_for: Callable[[str], AgentMemory],
    ) -> None:
        self.access = access
        self.policy = policy
        self.requests = requests
        self.source = source
        self.allowed = allowed
        self.answer = answer
        self.inboxes: dict[Identity, GuestInbox] = {}
        self.model_lock = asyncio.Lock()
        self.speaker = whatsapp_voice.Speaker()
        self.media_lock = media_lock
        self.memory_for = memory_for
        self._photos: deque[GuestInbox] = deque()

    def inbox(self, guest: Identity) -> GuestInbox:
        if guest not in self.inboxes:
            self.inboxes[guest] = GuestInbox(self, guest)
        return self.inboxes[guest]

    def remember_photo(self, inbox: GuestInbox) -> None:
        # One recent photo per guest, at most two across the entire guest list.
        if inbox in self._photos:
            self._photos.remove(inbox)
        self._photos.append(inbox)
        if len(self._photos) > 2:
            old = self._photos.popleft()
            text = whatsapp_media.private_history(old.history, keep=0)
            old.history.clear()
            old.history.extend(text)
            old.photo_target = None

    def consume(self, message: InboundMessage) -> bool:
        """Only an unambiguous owner message may continue into the owner's inbox."""
        meta = message.metadata
        media = "private_media" in meta
        if (
            meta.get("is_group") is not False
            or not isinstance(message.content, TextContent)
            or (not media and not message.content.body.strip())
            or len(message.content.body) > 4096
            or any(key in meta for key in ("poll_id", "group_media"))
        ):
            return True
        sender = Sender.read(message)
        if not sender or sender.phone_key == self.access.account:
            return True
        identity = Identity.from_sender(sender)
        request = not media and message.content.body.strip().casefold() in {
            "!access",
            "!accès",
            "!acces",
        }
        if self.access.owner and self.access.owner.overlaps(identity):
            return (
                request
                or not self.access.owner.matches(sender)
                or any(key.overlaps(identity) for key in self.policy.approved)
            )
        if any(k in meta for k in ("button_message_id", "callback_data")):
            return True
        if request:
            if (
                self.policy.requests
                and not any(key.overlaps(identity) for key in self.policy.approved)
                and self.allowed()
            ):
                self.requests.add(self.policy.grant, sender)
            return True
        guest = self.policy.match(sender)
        if guest and self.allowed():
            if media and not self.policy.chat_for(guest).accepts_media(
                meta["private_media"], message.content.body.strip()
            ):
                return True
            self.inbox(guest).submit(message)
        return True
