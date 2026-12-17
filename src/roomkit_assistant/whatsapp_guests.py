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

from roomkit_assistant.settings import load_settings
from roomkit_assistant.text_chat import text_chat_unavailable
from roomkit_assistant.whatsapp_access import Access, Digest, Identity, Sender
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


class Guests(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    grant: Digest
    requests: bool = False
    notify_requests: bool = True
    approved: tuple[Identity, ...] = Field(default=(), max_length=MAX_GUESTS)
    name: str = Field(default="Assistant", min_length=1, max_length=40, pattern=r"^[^\r\n]+$")
    typing: bool = True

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
    ) -> None:
        self.access = access
        self.policy = policy
        self.requests = requests
        self.source = source
        self.allowed = allowed
        self.answer = answer
        self.inboxes: dict[Identity, Inbox] = {}
        self._model = asyncio.Lock()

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
        matches = [key for key in self.policy.approved if key.overlaps(identity)]
        request = not media and message.content.body.strip().casefold() in {
            "!access",
            "!accès",
            "!acces",
        }
        if self.access.owner and self.access.owner.overlaps(identity):
            return request or bool(matches) or not self.access.owner.matches(sender)
        if media or any(k in meta for k in ("button_message_id", "callback_data")):
            return True
        if request:
            if self.policy.requests and not matches and self.allowed():
                self.requests.add(self.policy.grant, sender)
            return True
        if len(matches) == 1 and matches[0].matches(sender) and self.allowed():
            guest = matches[0]
            if guest not in self.inboxes:
                self.inboxes[guest] = self._inbox(guest)
            self.inboxes[guest].submit(message)
        return True

    def _inbox(self, guest: Identity) -> Inbox:
        history: deque[AIMessage] = deque(maxlen=12)
        seen: deque[str] = deque(maxlen=256)

        async def process(message: InboundMessage) -> None:
            mid = message.provider_message_id
            sender = Sender.read(message)
            recipient = guest.recipient(sender) if sender else ""
            if (
                not mid
                or mid in seen
                or not recipient
                or not isinstance(message.content, TextContent)
            ):
                return
            seen.append(mid)
            async with self._model:
                if not self.allowed():
                    return
                settings = load_settings()
                if text_chat_unavailable(settings):
                    return
                question = AIMessage(role="user", content=message.content.body)
                turn = Turn(
                    self.source,
                    recipient,
                    None,
                    self.allowed,
                    guest_name=self.policy.name,
                    guest_typing=self.policy.typing,
                )
                async with turn.activity.show() as pause:
                    if not self.allowed():
                        return
                    answer = await self.answer(settings, [*history, question], turn)
                    await pause()
                    if not self.allowed() or not isinstance(answer, str) or not answer.strip():
                        return
                    result = await self.source.send_text(recipient, answer)
                if result.success and result.provider_message_id:
                    seen.append(result.provider_message_id)
                    history.extend((question, AIMessage(role="assistant", content=answer)))
                    inbox.problem = ""
                else:
                    inbox.problem = "Guest reply unconfirmed. Check WhatsApp before retrying."

        inbox = Inbox(process)
        return inbox
