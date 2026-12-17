"""Ownership of one WhatsApp link. Never infer anyone's role from a display name."""

from __future__ import annotations

import hashlib
import math
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from roomkit.models import InboundMessage, TextContent

from roomkit_assistant.agent_profiles import WhatsAppAgentId

SETTING = "whatsapp_access"
NUMBER = "whatsapp_owner_number"
ALERTS = "whatsapp_owner_alerts"
OWNER_CHAT = "whatsapp_owner_chat"
# Empty is reserved for installations predating roles. A new link after
# unlinking, an invalid record or a different account must never inherit it.
UNASSIGNED = "{}"
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
_PHONE = re.compile(r"\+[1-9][0-9]{1,14}")
_LID = re.compile(r"[0-9]{1,32}@lid")
_OWNER_CODE = re.compile(r"([0-9]{3})[ \u00a0\u202f-]?([0-9]{3})")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def account_key(device: Any) -> str:
    account = getattr(device, "account", None)
    if isinstance(account, str) and _PHONE.fullmatch("+" + account):
        return _hash(account)
    return ""


def address_key(jid: object) -> str:
    if not isinstance(jid, str):
        return ""
    if _LID.fullmatch(jid):
        return _hash(jid)
    if jid.endswith("@s.whatsapp.net"):
        number = jid.removesuffix("@s.whatsapp.net")
        if _PHONE.fullmatch("+" + number):
            return _hash(number)
    return ""


@dataclass(frozen=True, repr=False)
class Sender:
    number: str
    lid: str

    @classmethod
    def read(cls, message: InboundMessage) -> Sender | None:
        """Use only authenticated addresses from the linked device's live transport."""
        meta = message.metadata
        raw = meta.get("raw_jid")
        if (
            message.channel_id != "whatsapp-personal"
            or meta.get("is_from_me") is not False
            or meta.get("is_offline") is not False
            or not message.provider_message_id
            or not isinstance(raw, str)
            or not address_key(raw)
        ):
            return None
        sender = message.sender_id
        number = sender if _PHONE.fullmatch(sender) else ""
        lid = raw if _LID.fullmatch(raw) else ""
        if lid:
            if not number and sender != lid:
                return None
        elif not number or raw != number[1:] + "@s.whatsapp.net":
            return None
        if meta.get("is_group") is False:
            chat = meta.get("chat_jid")
            if not isinstance(chat, str) or not address_key(chat) or meta.get("group_jid"):
                return None
            # A private chat may be addressed to the SDK-verified alternate JID.
            if chat != raw:
                if not lid and _LID.fullmatch(chat):
                    lid = chat
                elif not number or chat != number[1:] + "@s.whatsapp.net":
                    return None
        elif meta.get("is_group") is not True:
            return None
        return cls(number, lid)

    @classmethod
    def from_caller(cls, caller: str) -> Sender | None:
        """A call carries exactly one authenticated user address."""
        if _LID.fullmatch(caller):
            return cls("", caller)
        return cls(caller, "") if _PHONE.fullmatch(caller) else None

    @classmethod
    def from_number(cls, number: str) -> Sender | None:
        number = re.sub(r"[\s().-]", "", number)
        return cls(number, "") if _PHONE.fullmatch(number) else None

    @property
    def phone_key(self) -> str:
        return _hash(self.number[1:]) if self.number else ""

    @property
    def lid_key(self) -> str:
        return _hash(self.lid) if self.lid else ""

    @property
    def label(self) -> str:
        return (
            "••••" + self.number[-4:] if self.number else "WhatsApp ID ••••" + self.lid[:-4][-4:]
        )


class Identity(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    phone: Digest | None
    lid: Digest | None
    suffix: str = Field(pattern=r"^[0-9]{1,4}$")

    @classmethod
    def from_sender(cls, sender: Sender) -> Self:
        return cls(
            phone=sender.phone_key or None,
            lid=sender.lid_key or None,
            suffix=(sender.number[1:] or sender.lid[:-4])[-4:],
        )

    def matches(self, sender: Sender) -> bool:
        # A matching alias cannot override another, conflicting address.
        shared = [
            expected == actual
            for expected, actual in ((self.phone, sender.phone_key), (self.lid, sender.lid_key))
            if expected and actual
        ]
        return bool(shared) and all(shared)

    def overlaps(self, other: Identity) -> bool:
        return bool(
            (self.phone and self.phone == other.phone) or (self.lid and self.lid == other.lid)
        )

    def recipient(self, sender: Sender) -> str:
        if not self.matches(sender):
            return ""
        if self.phone and sender.phone_key == self.phone:
            return sender.number
        if self.lid and sender.lid_key == self.lid:
            return sender.lid
        return ""


class Owner(Identity):
    """The verified person who controls a dedicated assistant."""


class Access(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    account: Digest
    role: Literal["personal", "assistant"]
    revision: str = Field(default_factory=lambda: secrets.token_hex(16), pattern=r"^[a-f0-9]{32}$")
    owner: Owner | None = None

    @classmethod
    def read(cls, raw: object) -> Access | None:
        if not isinstance(raw, str) or not raw or raw == UNASSIGNED:
            return None
        try:
            access = cls.model_validate_json(raw)
        except ValidationError:
            return None
        if "revision" not in access.model_fields_set:
            return None
        owner = access.owner
        if owner and (
            access.role != "assistant"
            or not (owner.phone or owner.lid)
            or owner.phone == access.account
        ):
            return None
        return access

    @property
    def chat_grant(self) -> str:
        """Bind private replies to this link and this specific owner verification."""
        if self.role != "assistant" or not self.owner:
            return ""
        return _hash(
            f"owner-chat/{self.account}/{self.revision}/{self.owner.phone}/{self.owner.lid}"
        )

    @property
    def guest_grant(self) -> str:
        return _hash(f"guests/{self.chat_grant}") if self.chat_grant else ""

    def private_recipient(self, message: InboundMessage) -> str:
        """Reply only to an address authenticated both at verification and on this text."""
        if (
            self.role != "assistant"
            or not self.owner
            or message.metadata.get("is_group") is not False
        ):
            return ""
        sender = Sender.read(message)
        if not sender or sender.phone_key == self.account:
            return ""
        return self.owner.recipient(sender)

    def route(self, device: Any, number: str) -> tuple[str, str]:
        """Return the only possible alert destination and a revocable consent fingerprint."""
        if self.account != account_key(device):
            return "", ""
        if self.role == "personal":
            number = "+" + device.account
        elif (
            not self.owner
            or not isinstance(number, str)
            or not _PHONE.fullmatch(number)
            or self.owner.phone != _hash(number[1:])
        ):
            return "", ""
        return number, _hash(f"{self.account}/{self.role}/{self.revision}/{number}")


class ChatPermissions(BaseModel):
    """Optional private features. A new guest can exchange plain text only."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    reply_mode: Literal["text", "adaptive", "voice", "both"] = "text"
    incoming_calls: bool = False
    call_text: Literal["useful", "requested", "off"] = "off"
    web_search: bool = False
    photos: bool = False
    voice_notes: bool = False

    def accepts_media(self, kind: object, caption: str) -> bool:
        return (kind == "photo" and self.photos) or (
            kind == "voice" and self.voice_notes and not caption
        )


class PrivateChat(ChatPermissions):
    agent_id: WhatsAppAgentId = ""
    name: str = Field(default="Assistant", min_length=1, max_length=40, pattern=r"^[^\r\n]+$")
    typing: bool = True


class OwnerChat(PrivateChat):
    """Only a locally enabled, currently verified owner gets private AI replies."""

    grant: Digest
    thinking_reaction: bool = True
    call_text: Literal["useful", "requested", "off"] = "useful"
    remember: bool = False

    @classmethod
    def read(cls, raw: object, access: Access | None) -> OwnerChat | None:
        if not access or not access.owner or not isinstance(raw, str) or raw == "{}":
            return None
        try:
            chat = cls.model_validate_json(raw)
        except ValidationError:
            return None
        return chat if chat.grant == access.chat_grant else None


def personal_role(raw: object) -> bool:
    access = Access.read(raw)
    return raw == "" or bool(access and access.role == "personal")


def personal(raw: object, device: Any) -> bool:
    if raw == "":
        return True
    access = Access.read(raw)
    return bool(access and access.role == "personal" and access.account == account_key(device))


@dataclass(repr=False)
class OwnerCheck:
    """In-memory, one-use challenge. Acceptance still requires local confirmation."""

    account: str
    code: str = field(default_factory=lambda: f"{secrets.randbelow(1_000_000):06d}")
    attempts_left: int = 5
    expires: float = field(default_factory=lambda: time.monotonic() + 300)
    sender: Sender | None = None
    ready: bool = False

    @property
    def seconds_left(self) -> int:
        return max(0, math.ceil(self.expires - time.monotonic()))

    @property
    def expired(self) -> bool:
        return not self.seconds_left or not self.attempts_left

    def contains_code(self, body: str) -> bool:
        """Also suppress the displayed, spaced version in a misdirected message."""
        return bool(self.code) and any(
            first + last == self.code for first, last in _OWNER_CODE.findall(body)
        )

    def receive(self, message: InboundMessage) -> bool:
        if (
            self.expired
            or self.sender is not None
            or message.metadata.get("is_group") is not False
            or any(
                k in message.metadata
                for k in (
                    "button_message_id",
                    "callback_data",
                    "poll_id",
                    "private_media",
                    "group_media",
                )
            )
            or not isinstance(message.content, TextContent)
            or len(message.content.body) > 64
            or not self.code
            or not (match := _OWNER_CODE.fullmatch(message.content.body.strip()))
        ):
            return False
        sender = Sender.read(message)
        if sender is None or sender.phone_key == self.account:
            return False
        # Bound guesses across all senders. Ordinary texts and group traffic
        # cannot exhaust the code, and only the local user can start another check.
        if not secrets.compare_digest("".join(match.groups()), self.code):
            self.attempts_left -= 1
            if not self.attempts_left:
                self.code = ""
            return False
        self.sender = sender
        self.code = ""
        return True

    def confirm(self, device: Any) -> tuple[Access, str]:
        if (
            not self.sender
            or self.expired
            or not self.account
            or self.account != account_key(device)
        ):
            raise ValueError("Verification expired or the linked account changed.")
        sender, self.sender = self.sender, None
        self.expires = 0
        access = Access(account=self.account, role="assistant", owner=Owner.from_sender(sender))
        return access, sender.number
