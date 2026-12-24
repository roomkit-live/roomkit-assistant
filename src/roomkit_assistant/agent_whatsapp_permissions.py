"""Show only verified, assigned WhatsApp contexts. Never look up chats or contacts."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property

from roomkit_assistant import (
    whatsapp_agents,
    whatsapp_calls,
    whatsapp_groups,
    whatsapp_guests,
    whatsapp_media,
    whatsapp_permissions,
    whatsapp_welcome,
)
from roomkit_assistant.agent_permissions import (
    VOICE,
    Permission,
    model_tools,
    off,
    photos,
    text_problem,
    voice_problem,
    web_problem,
)
from roomkit_assistant.agent_profiles import AgentProfile
from roomkit_assistant.whatsapp_access import OWNER_CHAT, Access, Identity, OwnerChat, PrivateChat
from roomkit_assistant.whatsapp_accounts import Slot

CHAT = "chat"
GROUP = "Group"
OWNER = "Owner"
GUEST = "Guest"
MEMORY = "profile:memory"
_TEMPORARY = Permission("—", "RoomKit never saves guest or group history to disk.")
_FRESH = off("Each message or call starts without prior exchanges.", MEMORY)


@dataclass(frozen=True)
class Assignment:
    slot: Slot
    role: str
    label: str = field(compare=False)
    guest: Identity | None = field(default=None, repr=False)
    group: str = field(default="", repr=False)


@dataclass
class Preview:
    assignment: Assignment
    cells: dict[str, Permission]


@dataclass(repr=False)
class _Readiness:
    """Check model metadata once per preview, regardless of the number of guests."""

    settings: dict
    source: object
    text: Permission | None

    @cached_property
    def photo(self) -> Permission:
        return photos(self.settings, CHAT)

    @cached_property
    def speech(self) -> bool:
        return whatsapp_welcome.speech_configured(self.settings)

    @cached_property
    def private_media(self) -> bool:
        return whatsapp_permissions.supports_private_media(self.source)

    @cached_property
    def group_media(self) -> bool:
        return whatsapp_permissions.supports_group_media(self.source)


def _media(
    ready: _Readiness,
    chat: PrivateChat | whatsapp_groups.Profile,
) -> dict[str, Permission]:
    group = isinstance(chat, whatsapp_groups.Profile)
    media = ready.group_media if group else ready.private_media
    problem = ready.text or (None if media else off(whatsapp_media.UPDATE, "models"))
    if not chat.photos:
        photo = off("Photos are off for this chat.", CHAT)
    else:
        photo = problem or ready.photo
    if isinstance(chat, whatsapp_groups.Profile) and not chat.replies:
        voice = off("Group voice notes must be replies. Enable replies first.", CHAT)
    elif not chat.voice_notes:
        voice = off("Voice notes are off for this chat.", CHAT)
    elif problem:
        voice = problem
    elif not ready.speech:
        voice = off(whatsapp_media.SPEECH, VOICE)
    else:
        voice = Permission(
            "Allowed",
            "Only voice notes replying to the assistant."
            if group
            else "Accepts voice notes up to two minutes long.",
            CHAT,
        )
    return {"photos": photo, "voice_notes": voice}


def _private(
    ready: _Readiness,
    agent: AgentProfile,
    chat: PrivateChat,
    voice: Permission | None,
) -> dict[str, Permission]:
    settings = ready.settings
    effective = whatsapp_agents.effective_chat(agent, chat)
    result = _media(ready, chat)
    owner = isinstance(chat, OwnerChat)
    mode = agent.memory.owner if owner else agent.memory.guests
    result["recent_context"] = (
        _FRESH
        if mode == "off"
        else Permission(
            "Allowed", "Only earlier exchanges with this person, including calls.", MEMORY
        )
    )
    if not isinstance(chat, OwnerChat):
        result["remember"] = _TEMPORARY
    elif mode != "inherit":
        result["remember"] = off("This profile pauses reading and saving private history.", MEMORY)
    elif chat.remember:
        result["remember"] = Permission(
            "Allowed", "Private history is encrypted on this device.", CHAT
        )
    else:
        result["remember"] = off("Remember private chat is off on this account.", CHAT)
    result["messages"] = ready.text or Permission(
        "Allowed", "Private text replies are enabled.", CHAT
    )
    search = None
    if not chat.web_search:
        search = off("Allow web search is off for this chat.", CHAT)
    elif not effective.web_search:
        search = off("Search the web is off in this agent’s Tools.", "profile:tools")
    else:
        search = web_problem(settings)
    result["web_search"] = (
        search
        or ready.text
        or model_tools(settings, voice=False)
        or Permission(
            "Allowed", "This private chat and the agent both allow public web searches.", CHAT
        )
    )
    call: Permission | None
    if not chat.incoming_calls:
        call = off("Answer audio calls is off for this chat.", CHAT)
    elif whatsapp_calls.backend() is None:
        call = off(whatsapp_calls.UPDATE, "models")
    elif not owner and (refused := whatsapp_calls.guest_problem(settings)):
        call = off(refused, VOICE)
    else:
        call = voice
    result["incoming_calls"] = call or Permission("Allowed", "Answers private audio calls.", CHAT)
    call_tools = call or model_tools(settings, voice=True)
    result["call_search"] = (
        call_tools
        or search
        or Permission("Allowed", "Can search the public web during an incoming audio call.", CHAT)
    )
    if call_tools:
        text = call_tools
    elif chat.call_text == "off":
        text = off("Text during calls is off for this chat.", CHAT)
    elif effective.call_text == "off":
        text = off("Text during WhatsApp calls is off in this profile.", "profile:whatsapp")
    else:
        when = (
            "only when asked" if effective.call_text == "requested" else "when useful or requested"
        )
        text = Permission("Allowed", f"Can text the current caller {when}.", CHAT)
    result["call_text"] = text
    return result


def group_problem(
    raw: str,
    access: Access | None,
    groups: whatsapp_groups.Grants,
    peer: whatsapp_groups.Grants | None,
    key: str,
) -> str:
    """Use the same account checks in Permissions and Used in."""
    if (
        (raw and not access)
        or groups.access_revision != (access.revision if access else "")
        or (access and access.account != groups.account)
        or (
            access
            and access.role == "assistant"
            and (not access.owner or groups.profiles[key].audience == "others")
        )
    ):
        return "Review this account and approve the group again."
    if peer and key in peer.profiles:
        return "This group is enabled on both accounts. Keep only one."
    return ""


def previews(settings: dict, agent: AgentProfile) -> list[Preview]:
    """Resolve each slot against its own approvals, including inherited guest choices."""
    result: list[Preview] = []
    settings = agent.text_settings(settings)
    voice_settings = {**settings, **whatsapp_agents.call_overrides(agent)}
    source = whatsapp_permissions.source_type()
    ready = _Readiness(voice_settings, source, text_problem(settings))
    voice = voice_problem(voice_settings)
    for slot in Slot:
        raw = slot.raw(settings)
        access = Access.read(raw)
        values = slot.scoped(settings)
        issue = None
        if settings.get("whatsapp_enabled") is not True:
            issue = off("WhatsApp is disabled in Communications.", CHAT)
        elif slot.conflicts(settings):
            issue = off("Resolve the conflicting WhatsApp accounts.", CHAT)
        elif source is None:
            issue = off("Install the WhatsApp provider.", "models")
        owner = OwnerChat.read(values.get(OWNER_CHAT), access)
        guests = whatsapp_guests.Guests.read(values.get(whatsapp_guests.SETTING), access)
        chats: list[tuple[Assignment, PrivateChat]] = []
        if owner and owner.agent_id == agent.id:
            chats.append((Assignment(slot, OWNER, "Verified owner"), owner))
        if guests:
            explicit = {p.guest for p in guests.permissions if p.agent_id is not None}
            for index, guest in enumerate(guests.approved, 1):
                chat = guests.chat_for(guest)
                if chat.agent_id != agent.id:
                    continue
                name = f"Guest {index} · ••••{guest.suffix}"
                if guest not in explicit:
                    name += " · Default"
                chats.append((Assignment(slot, GUEST, name, guest), chat))
            if guests.agent_id == agent.id:
                chats.append(
                    (
                        Assignment(slot, GUEST, "New guests · Default"),
                        PrivateChat(agent_id=agent.id),
                    )
                )
        for assignment, private in chats:
            cells = _private(ready, agent, private, voice)
            if assignment.role == GUEST and assignment.guest is None and not ready.text:
                cells["messages"] = Permission(
                    "Allowed", "New guests start with text only after approval.", CHAT
                )
            result.append(Preview(assignment, dict.fromkeys(cells, issue) if issue else cells))

        groups = whatsapp_groups.Grants.read(values.get(whatsapp_groups.SETTING))
        if not groups:
            continue
        peer = whatsapp_groups.Grants.read(settings.get(slot.other.key(whatsapp_groups.SETTING)))
        dedicated = bool(access and access.role == "assistant")
        for index, (key, group) in enumerate(groups.profiles.items(), 1):
            if group.agent_id != agent.id:
                continue
            problem = issue
            if reason := group_problem(raw, access, groups, peer, key):
                problem = off(reason, CHAT)
            elif not callable(getattr(source, "reply_text", None)):
                problem = off(whatsapp_groups.UPDATE, "models")
            elif (
                not dedicated
                and group.audience != "others"
                and not whatsapp_permissions.supports_own_groups(source)
            ):
                problem = off(whatsapp_groups.UPDATE_OWN, "models")
            cells = _media(ready, group)
            discussion = group.include_discussion and agent.memory.groups == "inherit"
            cells["recent_context"] = (
                _FRESH
                if agent.memory.groups == "off"
                else Permission(
                    "Allowed",
                    "Recent discussion in this group."
                    if discussion
                    else "Only exchanges with the assistant in this group.",
                    MEMORY,
                )
            )
            cells["remember"] = _TEMPORARY
            audience = {
                "everyone": "everyone",
                "owner": "the owner only",
                "others": "other members only",
            }
            cells["messages"] = ready.text or Permission(
                "Allowed", f"Replies when addressed by {audience[group.audience]}.", CHAT
            )
            label = f"Group {index} · {'Assistant' if dedicated else 'Personal'} · @{group.name}"
            target = Assignment(slot, GROUP, label, group=key)
            result.append(Preview(target, dict.fromkeys(cells, problem) if problem else cells))
    return result
