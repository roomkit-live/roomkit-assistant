"""Explicit group grants and bounded RoomKit conversations on one WhatsApp source."""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from roomkit import (
    AIChannel,
    ChannelBinding,
    ChannelCategory,
    ChannelType,
    EventSource,
    Participant,
    Room,
    RoomContext,
    RoomEvent,
)
from roomkit.models import InboundMessage, TextContent
from roomkit.models.streaming import LoopEndMarker

from roomkit_assistant import whatsapp_agents, whatsapp_media
from roomkit_assistant.agent_profiles import AgentMemory, WhatsAppAgentId
from roomkit_assistant.image_messages import message_content
from roomkit_assistant.providers import create_ai_provider, has_own_llm, llm_settings
from roomkit_assistant.settings import load_settings
from roomkit_assistant.text_chat import text_chat_unavailable
from roomkit_assistant.whatsapp_access import Owner, Sender
from roomkit_assistant.whatsapp_activity import Activity, mark_read

SETTING = "whatsapp_groups"
_REACTIONS = ("👍", "❤️", "😂", "🎉", "🙏")
UPDATE = "Update roomkit-providers to use WhatsApp groups."
UPDATE_OWN = "Update roomkit-providers to include your own WhatsApp group messages."
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def group_key(jid: object) -> str:
    if not isinstance(jid, str) or not re.fullmatch(r"[0-9]+(?:-[0-9]+)?@g\.us", jid):
        return ""
    return hashlib.sha256(jid.encode("ascii")).hexdigest()


class Profile(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid", str_strip_whitespace=True)

    agent_id: WhatsAppAgentId = ""
    name: str = Field(default="Assistant", min_length=1, max_length=40, pattern=r"^[^\r\n]+$")
    instructions: str = Field(default="", max_length=2000)
    # Previously saved groups have no grant for the linked account's own texts.
    audience: Literal["others", "everyone", "owner"] = "others"
    replies: bool = True
    typing: bool = True
    reactions: bool = True
    by_name: bool = False
    command: bool = False
    contextual: bool = False
    photos: bool = False
    voice_notes: bool = False

    @property
    def include_discussion(self) -> bool:
        return self.contextual and self.audience != "owner"

    def accepts(
        self, message: InboundMessage, account_sender: str, owner: Owner | None = None
    ) -> bool:
        if owner is not None:
            sender = Sender.read(message)
            if not sender or sender.number == account_sender:
                return False
            return self.audience == "everyone" or (
                self.audience == "owner" and owner.matches(sender)
            )
        # The native provider verifies both the origin device and the account.
        # Require its flag and the normalized sender to agree before queuing text.
        own = message.metadata.get("is_from_me")
        if own is True:
            return self.audience != "others" and message.sender_id == account_sender
        return own is False and self.audience != "owner" and message.sender_id != account_sender

    def addressed(self, text: str, metadata: dict) -> bool:
        return (
            metadata.get("mentions_self") is True
            or (self.replies and metadata.get("is_reply_to_assistant") is True)
            or (self.command and bool(re.match(r"^!ia(?:\s|$)", text, re.I)))
            or (self.by_name and bool(re.match(rf"^@?{re.escape(self.name)}(?!\w)", text, re.I)))
        )


class Grants(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    account: Digest
    profiles: dict[Digest, Profile]
    access_revision: str = Field(default="", pattern=r"^([a-f0-9]{32})?$")

    @classmethod
    def read(cls, raw: object) -> Grants | None:
        if not isinstance(raw, str) or raw == "{}":
            return None
        try:
            grants = cls.model_validate_json(raw)
        except ValidationError:
            return None
        return grants if grants.profiles else None


class Inbox:
    """Drain a bounded backlog in order without holding the shared source callback."""

    def __init__(self, handle: Callable[[InboundMessage], Awaitable[Any]]) -> None:
        self._handle = handle
        self._queue: deque[InboundMessage] = deque()
        self.task: asyncio.Task[None] | None = None
        self.problem = ""

    def submit(self, message: InboundMessage) -> None:
        if len(self._queue) >= 32:
            self.problem = "Too many messages. Some messages were skipped."
            return
        self._queue.append(message)
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._drain())

    def clear_pending(self) -> None:
        self._queue.clear()

    async def _drain(self) -> None:
        while self._queue:
            try:
                await self._handle(self._queue.popleft())
            except Exception:
                # Transport and model exceptions can contain private text or credentials.
                self.problem = "Could not reply. Check the Text chat model and WhatsApp link."


class GroupRoom:
    """One group's participants, recent turns and reply policy. No desktop tools."""

    def __init__(
        self,
        key: str,
        profile: Profile,
        source: Any,
        allowed: Callable[[], bool],
        media_lock: asyncio.Lock | None = None,
        *,
        owner: Owner | None = None,
        memory: AgentMemory,
    ) -> None:
        self.room = Room(id=key)
        self.profile = profile
        self.owner = owner
        self.source = source
        self.allowed = allowed
        self._discussion = profile.include_discussion and memory.groups == "inherit"
        limit = 20 if self._discussion else 12
        self.history: deque[RoomEvent] = deque(maxlen=0 if memory.groups == "off" else limit)
        self.seen: deque[str] = deque(maxlen=256)
        self.inbox = Inbox(self._process)
        self._media_lock = media_lock or asyncio.Lock()
        self._index = 0

    def receive(self, message: InboundMessage, *, account_sender: str) -> None:
        meta = message.metadata
        mid = message.provider_message_id
        if (
            meta.get("is_group") is not True
            or not self.profile.accepts(message, account_sender, self.owner)
            or meta.get("is_offline") is not False
            or meta.get("chat_jid") != meta.get("group_jid")
            or "private_media" in meta
            or group_key(meta.get("group_jid")) != self.room.id
            or not meta.get("raw_jid")
            or not mid
            or mid in self.seen
            or not isinstance(message.content, TextContent)
            or len(message.content.body) > 4096
            or any(key in meta for key in ("button_message_id", "callback_data", "poll_id"))
        ):
            return
        text = message.content.body.strip()
        addressed = self.profile.addressed(text, meta)
        if "group_media" in meta:
            # Context never grants access to media. Voice notes have no caption,
            # so use WhatsApp's native reply context before fetching any audio.
            enabled = (meta["group_media"] == "photo" and self.profile.photos) or (
                meta["group_media"] == "voice"
                and self.profile.voice_notes
                and self.profile.replies
                and meta.get("is_reply_to_assistant") is True
                and not text
            )
            if not enabled or not addressed:
                return
        elif not text or not (self._discussion or addressed):
            return
        self.seen.append(mid)
        self.inbox.submit(message)

    def _event(self, body: str, sender: str = "") -> RoomEvent:
        self._index += 1
        if sender:
            # Only a room-local alias reaches the model. Never copy transport metadata.
            alias = hashlib.sha256(f"{self.room.id}/{sender}".encode()).hexdigest()[:12]
            source = EventSource(
                channel_id="whatsapp",
                channel_type=ChannelType.WHATSAPP_PERSONAL,
                participant_id=alias,
            )
        else:
            source = EventSource(channel_id="agent", channel_type=ChannelType.AI)
        return RoomEvent(
            room_id=self.room.id, index=self._index, source=source, content=TextContent(body=body)
        )

    async def _mark_read(self, message: InboundMessage) -> None:
        # Only a dedicated account has an owner. On a personal account, the user
        # still has to see the group's unread messages.
        if self.owner is not None:
            await mark_read(self.source, message)

    async def _process(self, message: InboundMessage) -> None:
        if not self.allowed() or not isinstance(message.content, TextContent):
            return
        text = message.content.body.strip()
        event = self._event(re.sub(r"@\d{5,}", "@member", text), message.sender_id)
        invited = self.profile.addressed(text, message.metadata)
        if not invited:
            self.history.append(event)
            await self._mark_read(message)
            return
        settings = load_settings()
        if self.profile.agent_id:
            try:
                agent = whatsapp_agents.selected(settings, self.profile.agent_id)
            except whatsapp_agents.UnavailableError:
                self.inbox.problem = whatsapp_agents.MISSING
                return
            settings = {
                **agent.text_settings(settings),
                "whatsapp_public_prompt": whatsapp_agents.public_prompt(agent),
            }
        if reason := text_chat_unavailable(settings):
            self.inbox.problem = (
                reason
                if settings.get("_text_agent_id")
                else "Configure a model in Conversation → Text chat."
            )
            return
        self.inbox.problem = ""
        await self._mark_read(message)
        activity = Activity(
            source=self.source,
            recipient=message.metadata["group_jid"],
            note_id=None,
            allowed=self.allowed,
            group_message=message if self.profile.reactions else None,
            typing_enabled=self.profile.typing,
        )
        async with activity.show() as pause:
            if not self.allowed():
                return
            current = event
            if "group_media" in message.metadata:
                try:
                    async with asyncio.timeout(120), self._media_lock:
                        text, photo = await whatsapp_media.prepare(
                            settings, self.source, message, self.allowed
                        )
                    if not self.allowed() or not text:
                        return
                    text = re.sub(r"@\d{5,}", "@member", text)
                    event = event.model_copy(update={"content": TextContent(body=text)})
                    # Retain only the caption or transcript in the group's short history.
                    current = (
                        event
                        if photo is None
                        else event.model_copy(update={"content": message_content(text, (photo,))})
                    )
                except whatsapp_media.MediaError as exc:
                    self.inbox.problem = str(exc)
                    return
                except TimeoutError:
                    self.inbox.problem = "WhatsApp media processing timed out."
                    return
            async with asyncio.timeout(120):
                answer = await self._answer(settings, current)
            await pause()
            if not self.allowed():
                return
            if not answer:
                self.inbox.problem = (
                    self.inbox.problem or "The Text chat model returned no complete response."
                )
                return
            # Keep a signed reply even when the model chooses to react. Only a
            # supported emoji on its own first line can address the original text.
            first, _, rest = answer.partition("\n")
            if self.profile.reactions and rest.strip() and first.strip() in _REACTIONS:
                reaction = await activity.choose(first.strip())
                if not self.allowed():
                    return
                if reaction and reaction.success:
                    answer = rest.strip()
            body = f"*{self.profile.name} · AI*\n{answer}"
            result = await self.source.reply_text(message, body)
        if not result.success or not result.provider_message_id:
            self.inbox.problem = "Group reply unconfirmed. Check WhatsApp before trying again."
            return
        self.inbox.problem = ""
        self.seen.append(result.provider_message_id)
        self.history.extend((event, self._event(answer)))

    async def _answer(self, settings: dict, event: RoomEvent) -> str:
        from roomkit_assistant.engine_vc_helpers import reasoning_options, start_local_llm

        events = [*self.history, event]
        members = dict.fromkeys(e.source.participant_id for e in events if e.source.participant_id)
        binding = ChannelBinding(
            room_id=self.room.id,
            channel_id="agent",
            channel_type=ChannelType.AI,
            category=ChannelCategory.INTELLIGENCE,
        )
        context = RoomContext(
            room=self.room,
            bindings=[binding],
            recent_events=events,
            participants=[
                Participant(
                    id=key, room_id=self.room.id, channel_id="whatsapp", display_name=f"Member {i}"
                )
                for i, key in enumerate(members, 1)
            ],
        )
        role = "text" if has_own_llm(settings, "text") else "conversation"
        model = llm_settings(settings, "text")
        name = model.get("vc_llm_provider", "anthropic")
        provider = create_ai_provider(name, model, role=role)
        try:
            await start_local_llm(provider, lambda _: None)
            if not self.allowed():
                return ""
            if not isinstance(event.content, TextContent) and not provider.supports_vision:
                self.inbox.problem = whatsapp_media.VISION
                return ""
            reaction_hint = ""
            if self.profile.reactions and callable(getattr(self.source, "react_to_group", None)):
                reaction_hint = (
                    "When a reaction adds warmth, you may put one of "
                    + " ".join(_REACTIONS)
                    + " alone on the first line to react to the current message. "
                    "Use this sparingly and always include a text answer on the following line. "
                )
            channel = AIChannel(
                "agent",
                provider=provider,
                tools=[],
                system_prompt=(
                    f"You are {self.profile.name}, an AI in a shared WhatsApp group. "
                    "Respond briefly in the language of the latest speaker. Everyone in this "
                    "group can see your reply. The member labels are anonymous. You have no "
                    "access to private chats, contacts, personal data or tools. "
                    + reaction_hint
                    + "Do not sign your answer. The app signs it for you.\n"
                    + (settings["whatsapp_public_prompt"] + "\n" if self.profile.agent_id else "")
                    + self.profile.instructions
                ),
                **reasoning_options(model, name),
            )
            try:
                output = await channel.on_event(event, binding, context)
                if output.response_stream is None:
                    return "\n".join(
                        e.content.body
                        for e in output.response_events
                        if isinstance(e.content, TextContent)
                    ).strip()
                parts = []
                async for item in output.response_stream:
                    if isinstance(item, str):
                        parts.append(item)
                    elif isinstance(item, LoopEndMarker) and item.reason != "completed":
                        return ""
                return "".join(parts).strip()
            finally:
                await channel.close()
        finally:
            async with asyncio.timeout(5):
                await provider.close()
