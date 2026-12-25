"""Read account grants and negotiate a WhatsApp source with the installed provider."""

from __future__ import annotations

import inspect
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from roomkit_assistant import (
    whatsapp_agents,
    whatsapp_groups,
    whatsapp_guests,
    whatsapp_media,
)
from roomkit_assistant.agent_profiles import AgentMemory, AgentProfile
from roomkit_assistant.settings import load_setting
from roomkit_assistant.whatsapp_access import (
    OWNER_CHAT,
    Access,
    OwnerChat,
    account_key,
)
from roomkit_assistant.whatsapp_accounts import Slot

SETTING = "whatsapp_self_chat_account"
UPDATE = "Update roomkit-providers to use WhatsApp self-chat."
RELINK = "The linked account changed. Enable self-chat again for the current account."
# Answer private messages missed during a restart or while the computer slept.
OFFLINE_GRACE_SECONDS = 3600


def assignments(
    owner: OwnerChat | None,
    guests: whatsapp_guests.Guests | None,
    groups: whatsapp_groups.Grants | None,
) -> list[str]:
    """Explicit assignments only. An inherited guest choice follows its account."""
    keys = []
    if owner:
        keys.append(owner.agent_id)
    if guests:
        keys.append(guests.agent_id)
        keys.extend(p.agent_id for p in guests.permissions if p.agent_id)
    if groups:
        keys.extend(p.agent_id for p in groups.profiles.values())
    return [key for key in keys if key]


def usage(settings: dict) -> Counter[str]:
    counts: Counter[str] = Counter()
    for slot in Slot:
        values = slot.scoped(settings)
        access = Access.read(slot.raw(settings))
        counts.update(
            assignments(
                OwnerChat.read(values.get(OWNER_CHAT), access),
                whatsapp_guests.Guests.read(values.get(whatsapp_guests.SETTING), access),
                whatsapp_groups.Grants.read(values.get(whatsapp_groups.SETTING)),
            )
        )
    return counts


@dataclass(frozen=True)
class Permissions:
    personal: str
    groups: whatsapp_groups.Grants | None
    access: Access | None
    owner_chat: OwnerChat | None
    guests: whatsapp_guests.Guests | None
    # Include only referenced records in the live consent check. An unrelated agent
    # edit must not stop calls or empty chat history on this account.
    agents: dict[str, AgentProfile] = field(default_factory=dict, repr=False)

    def memory_for(self, key: str) -> AgentMemory:
        """Resolve once per inbox against the same grant snapshot as allowed()."""
        if not key:
            return AgentMemory()
        agent = self.agents.get(key)
        if not agent:
            # A missing assignment must never restore the account's saved history.
            return AgentMemory(owner="off", guests="off", groups="off")
        return agent.memory

    @property
    def calls_enabled(self) -> bool:
        return bool(
            (self.owner_chat and self.owner_chat.incoming_calls)
            or (self.guests and self.guests.calls_enabled)
        )

    @classmethod
    def read(cls, slot: Slot) -> Permissions | None:
        if load_setting("whatsapp_enabled") is not True:
            return None
        personal = slot.read(SETTING)
        groups = whatsapp_groups.Grants.read(slot.read(whatsapp_groups.SETTING))
        raw = slot.raw()
        access = Access.read(raw)
        if (raw != "" and access is None) or slot.conflicts():
            return None
        owner_chat = None
        guests = None
        if access and access.role == "assistant":
            if not access.owner:
                return None
            personal = ""
            owner_chat = OwnerChat.read(slot.read(OWNER_CHAT), access)
            guests = whatsapp_guests.Guests.read(slot.read(whatsapp_guests.SETTING), access)
        if groups and groups.access_revision != (access.revision if access else ""):
            groups = None
        # Do not let two sources answer in the same room, even with stale settings.
        if groups:
            peer = whatsapp_groups.Grants.read(slot.other.read(whatsapp_groups.SETTING))
            if peer and groups.profiles.keys() & peer.profiles.keys():
                unique = {k: v for k, v in groups.profiles.items() if k not in peer.profiles}
                groups = groups.model_copy(update={"profiles": unique}) if unique else None
        if not (personal or groups or owner_chat or guests):
            return None
        keys = set(assignments(owner_chat, guests, groups))
        available = whatsapp_agents.profiles(load_setting("agent_profiles")) if keys else {}
        agents = {key: available[key] for key in keys if key in available}
        return cls(personal, groups, access, owner_chat, guests, agents)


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


def supports_group_media(factory: Any) -> bool:
    try:
        return "group_media" in inspect.signature(factory).parameters and callable(
            getattr(factory, "download_group_media", None)
        )
    except (TypeError, ValueError):
        return False


def supports_private_media(factory: Any) -> bool:
    try:
        return "private_media" in inspect.signature(factory).parameters and callable(
            getattr(factory, "download_private_media", None)
        )
    except (TypeError, ValueError):
        return False


def dedicated_options(factory: Any) -> dict[str, Any]:
    """What an assistant's own number needs when nobody looks after its phone."""
    wanted = {"delivery_receipts": True, "offline_grace": OFFLINE_GRACE_SECONDS}
    try:
        supported = inspect.signature(factory).parameters
    except (TypeError, ValueError):
        return {}
    return {name: value for name, value in wanted.items() if name in supported}


def supports_own_groups(factory: Any) -> bool:
    """Older sources cannot distinguish the owner's group texts from local sends."""
    try:
        return "own_group_messages" in inspect.signature(factory).parameters
    except (TypeError, ValueError):
        return False


@dataclass(frozen=True)
class Connection:
    source: Any = None
    profiles: dict[str, whatsapp_groups.Profile] = field(default_factory=dict)
    problem: str = ""


def connect(
    device: Any, factory: Any, permissions: Permissions, *, text_ready: bool
) -> Connection:
    """Negotiate media capabilities and keep calls and requests independent of text."""
    problem = ""
    account = account_key(device)
    if permissions.access and permissions.access.account != account:
        problem = "The linked account changed. Choose its role again."
        return Connection(problem=problem)
    dedicated = permissions.access and permissions.access.role == "assistant"
    personal = bool(account and account == permissions.personal)
    groups = permissions.groups
    profiles = groups.profiles if groups and account == groups.account else {}
    if dedicated:
        profiles = {k: p for k, p in profiles.items() if p.audience != "others"}
    if profiles and not callable(getattr(factory, "reply_text", None)):
        problem = whatsapp_groups.UPDATE
        profiles = {}
    options = dedicated_options(factory) if dedicated else {}
    if not dedicated and any(profile.audience != "others" for profile in profiles.values()):
        if supports_own_groups(factory):
            options["own_group_messages"] = True
        else:
            problem = whatsapp_groups.UPDATE_OWN
            profiles = {k: p for k, p in profiles.items() if p.audience == "others"}
    if any(
        profile.photos or (profile.voice_notes and profile.replies)
        for profile in profiles.values()
    ):
        if supports_group_media(factory):
            options["group_media"] = True
        else:
            problem = whatsapp_media.UPDATE
    owner_chat = permissions.owner_chat
    if (owner_chat and (owner_chat.photos or owner_chat.voice_notes)) or (
        permissions.guests and permissions.guests.media_enabled
    ):
        if supports_private_media(factory):
            options["private_media"] = True
        else:
            problem = whatsapp_media.UPDATE
    if not (personal or profiles or permissions.owner_chat or permissions.guests):
        problem = problem or (
            RELINK
            if permissions.personal
            else "The linked account changed. Enable groups again for this account."
        )
        return Connection(problem=problem)
    if not text_ready:
        if not permissions.calls_enabled and (
            not permissions.guests or not permissions.guests.requests
        ):
            problem = "Configure a model in Conversation → Text chat."
            return Connection(problem=problem)
        problem = (
            "Configure Text chat for messages. Call permissions still apply."
            if permissions.calls_enabled
            else "Listening for requests. Configure Text chat for AI replies."
        )
    source = factory(device, groups=bool(profiles), live_only=True, self_chat=personal, **options)
    return Connection(source, profiles, problem)
