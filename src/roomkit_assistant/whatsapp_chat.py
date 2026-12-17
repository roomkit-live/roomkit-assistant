"""Coordinate linked WhatsApp accounts, verification and listener lifetimes."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from functools import cache
from typing import Any

from roomkit.models import InboundMessage, InboundResult
from roomkit.sources import SourceStatus

from roomkit_assistant import (
    phone_tools,
    whatsapp_guests,
    whatsapp_memory,
    whatsapp_welcome,
)
from roomkit_assistant.settings import (
    WHATSAPP_ACCOUNT_DEFAULTS,
    load_settings,
    save_settings,
)
from roomkit_assistant.text_chat import text_chat_unavailable
from roomkit_assistant.whatsapp_access import (
    NUMBER,
    OWNER_CHAT,
    Access,
    Identity,
    OwnerChat,
    OwnerCheck,
    account_key,
)
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.whatsapp_incoming import listen_calls
from roomkit_assistant.whatsapp_permissions import (
    RELINK,
    SETTING,
    UPDATE,
    Permissions,
    connect,
    source_type,
    supports_group_media,
    supports_own_groups,
    supports_private_media,
)
from roomkit_assistant.whatsapp_session import ChatSession

__all__ = [
    "RELINK",
    "SETTING",
    "UPDATE",
    "WhatsAppChat",
    "account_key",
    "chat_service",
    "source_type",
    "supports_group_media",
    "supports_own_groups",
    "supports_private_media",
]

FAILED = "WhatsApp replies stopped. Check the link and close Settings to retry."


class WhatsAppChat:
    """The app owns the listener even while no desktop conversation is open."""

    def __init__(self, slot: Slot = Slot.PRIMARY) -> None:
        self.slot = slot
        self._other = WhatsAppChat(Slot.SECOND) if slot is Slot.PRIMARY else None
        self._running = False
        self._engine: Any = None
        self._session: ChatSession | None = None
        self._listener: asyncio.Task[None] | None = None
        self._changes: set[asyncio.Task[None]] = set()
        self._lock = asyncio.Lock()
        self._verification: asyncio.Task[Any] | None = None
        self.requests = whatsapp_guests.Requests()
        self.welcomes = whatsapp_welcome.Welcomes()
        self._erase_problem = ""
        self.problem = ""

    def for_slot(self, slot: Slot) -> WhatsAppChat:
        if slot is self.slot:
            return self
        if self._other is None:
            raise ValueError("No such WhatsApp account")
        return self._other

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
    def listening_to_self(self) -> bool:
        return self.connected and self._session is not None and self._session.personal

    @property
    def listening_to_owner(self) -> bool:
        return (
            self.connected
            and self._session is not None
            and self._session.permissions.owner_chat is not None
        )

    def approve_request(self, grant: str, guest: Identity) -> bool:
        """Commit a pending request on its original link, without applying other edits."""
        session = self._session
        sender = self.requests.pending(grant).get(guest)
        if (
            not self._running
            or not session
            or not session.guests
            or session.check
            or not sender
            or not session.allowed()
        ):
            return False
        policy = session.guests.policy
        if not policy.requests or policy.grant != grant:
            return False
        # Revalidate the combined list, including capacity, owner and alias conflicts.
        raw = policy.model_copy(update={"approved": (*policy.approved, guest)}).model_dump_json()
        updated = whatsapp_guests.Guests.read(raw, session.permissions.access)
        if not updated:
            return False
        save_settings(self.slot.store({whatsapp_guests.SETTING: raw}))
        if self.slot.read(whatsapp_guests.SETTING) != raw:
            return False
        # This change only adds a guest. Keep existing inboxes, history and calls alive.
        session.permissions = replace(session.permissions, guests=updated)
        session.guests.policy = updated
        self.requests.sync(updated)
        self.welcomes.approved_request(grant, guest, sender)
        self._start_welcome(session)
        return True

    @property
    def guest_status(self) -> str:
        session = self._session
        if not session or not session.guests:
            return self.problem
        policy = session.guests.policy
        if self.on_guest_call:
            return (
                "In a WhatsApp call with an approved guest."
                if self.on_call
                else "Preparing a guest call…"
            )
        if policy.calls_enabled and session.call_problem:
            return session.call_problem
        if self.problem or self.welcomes.guest_problem:
            return self.problem or self.welcomes.guest_problem
        for inbox in session.guests.inboxes.values():
            if inbox.problem:
                return inbox.problem
        if not self.connected:
            return "Connecting to WhatsApp…"
        if policy.calls_enabled:
            if session.call:
                return "Listening for guest messages. The phone line is busy."
            if not session.calls_ready:
                return "Starting the WhatsApp call listener…"
            if policy.requests:
                return "Listening for private requests, guest messages and authorized calls."
            return "Listening for guest messages and authorized calls."
        if policy.requests:
            return "Listening for private requests and approved guests."
        return "Listening for approved guests."

    @property
    def group_status(self) -> str:
        if self.problem:
            return self.problem
        if session := self._session:
            for room in session.groups.values():
                if room.inbox.problem:
                    return room.inbox.problem
            if session.groups:
                return (
                    "Listening for new group messages."
                    if self.connected
                    else "Connecting to WhatsApp…"
                )
        return ""

    @property
    def on_call(self) -> bool:
        return bool(self._session and self._session.call and self._session.call.connected)

    @property
    def on_guest_call(self) -> bool:
        return bool(self._session and self._session.call and self._session.call.guest)

    def hangup(self) -> None:
        if self._session and self._session.call:
            self._session.call.ended.set()

    @property
    def status(self) -> str:
        session = self._session
        if session and session.call:
            if self.on_guest_call:
                return self.guest_status
            return (
                "In a WhatsApp call with the verified owner."
                if self.on_call
                else "Preparing the WhatsApp call…"
            )
        if self.problem:
            return self.problem
        if session:
            if not session.personal and not session.permissions.owner_chat:
                return ""
            if self.connected:
                chat = session.permissions.owner_chat
                if chat and chat.incoming_calls:
                    listening = (
                        "Listening for private messages and calls from the verified owner."
                        if session.calls_ready
                        else "Starting the WhatsApp call listener…"
                    )
                elif chat:
                    listening = "Listening for private messages from the verified owner."
                else:
                    listening = "Listening for new notes to yourself."
                return (
                    session.call_problem
                    or session.problem
                    or session.notes.problem
                    or self.welcomes.owner_problem
                    or listening
                )
            return "Connecting to WhatsApp…"
        return ""

    @property
    def memory_problem(self) -> str:
        return self._erase_problem or (self._session.memory_problem if self._session else "")

    def clear_memory(self) -> bool:
        """Forget this slot's private owner conversation, including work in flight."""
        if self._session and self._session.permissions.owner_chat:
            self._session.forget()
        self._erase_problem = (
            "" if whatsapp_memory.prune(self.slot) else whatsapp_memory.DELETE_FAILED
        )
        return not self._erase_problem

    def start(self, engine: Any = None) -> None:
        self._running = True
        self._engine = engine
        if self._other:
            self._other._running = True
            self._other._engine = engine
        self.apply()

    def apply(self) -> None:
        if not self._running:
            return
        if self._other:
            self._other.apply()
        # Turning WhatsApp off pauses the listener. Only revoking the private
        # grant, its media permissions or memory removes the owner's snapshot.
        access = Access.read(self.slot.raw())
        owner = OwnerChat.read(self.slot.read(OWNER_CHAT), access)
        guests = whatsapp_guests.Guests.read(self.slot.read(whatsapp_guests.SETTING), access)
        self.welcomes.sync(access, owner, guests)
        self._erase_problem = (
            "" if whatsapp_memory.prune(self.slot, owner) else whatsapp_memory.DELETE_FAILED
        )
        permissions = Permissions.read(self.slot)
        if not permissions:
            self.welcomes.expire()
        self.requests.sync(permissions.guests if permissions else None)
        if (session := self._session) and session.permissions != permissions:
            if (
                permissions
                and permissions.guests
                and session.guests
                and session.guests.policy.model_copy(
                    update={"notify_requests": permissions.guests.notify_requests}
                )
                == permissions.guests
                and replace(session.permissions, guests=permissions.guests) == permissions
            ):
                # A desktop alert preference can change during a call.
                session.guests.policy = permissions.guests
                session.permissions = permissions
            else:
                session.closed = True
        if not permissions and not self._session:
            self.problem = ""
            return
        task = asyncio.ensure_future(self._sync())
        self._changes.add(task)
        task.add_done_callback(self._changes.discard)

    async def _stop_listener(self) -> None:
        if session := self._session:
            session.closed = True
            await session.source.stop()
            if self._listener:
                await self._listener

    async def verify_owner(self, check: OwnerCheck) -> None:
        """Borrow the live listener, or open a temporary text-only source without an AI."""
        if self._verification is not None:
            raise RuntimeError("Already verifying an owner")
        self._verification = asyncio.current_task()
        try:
            async with asyncio.timeout(300), self._lock:
                device = self.slot.device()
                if not check.account or account_key(device) != check.account:
                    raise ValueError("Linked account changed")
                session = self._session
                if session:
                    if session.closed or session.grant != check.account:
                        raise ValueError("Check the linked account")
                    session.check = check
                    try:
                        while self._session is session and not session.closed:
                            check.ready = self.connected
                            if check.sender or check.expired:
                                return
                            await asyncio.sleep(0.1)
                        raise RuntimeError("Listener stopped")
                    finally:
                        session.check = None

                factory = source_type()
                if not factory:
                    raise RuntimeError(UPDATE)
                source = factory(device, groups=False, live_only=True, self_chat=False)

                async def receive(message: InboundMessage) -> InboundResult:
                    check.receive(message)
                    return InboundResult()

                listener = asyncio.create_task(source.start(receive))
                try:
                    while not listener.done():
                        check.ready = source.status == SourceStatus.CONNECTED
                        if check.sender or check.expired:
                            return
                        await asyncio.sleep(0.1)
                    raise RuntimeError("Listener stopped")
                finally:
                    try:
                        await source.stop()
                    finally:
                        if not listener.done():
                            listener.cancel()
                        await asyncio.gather(listener, return_exceptions=True)
        finally:
            self._verification = None

    async def unlink(self, expected: str, *, local_only: bool = False) -> None:
        """Release the shared listener before taking the exclusive device lock."""
        async with self._lock:
            device = self.slot.device()
            if not expected or expected != account_key(device):
                raise phone_tools.PhoneSetupError(
                    "The linked account changed. Check the link again."
                )
            if not callable(getattr(device, "unlink", None)):
                raise phone_tools.PhoneSetupError("Update roomkit-providers to unlink WhatsApp.")
            if self._session and self._session.grant != expected:
                raise phone_tools.PhoneSetupError(
                    "The active WhatsApp account changed. Try again."
                )
            if device.line_busy:
                raise BlockingIOError("WhatsApp line in use")
            restart = self._session is not None
            try:
                await self._stop_listener()
                await device.unlink(local_only=local_only)
            except (Exception, asyncio.CancelledError):
                if restart:
                    self.apply()
                raise

            # Unlink takes effect immediately, even if Settings is dismissed.
            self.requests.sync(None)
            self.welcomes.sync(None, None, None)
            save_settings(self.slot.store(WHATSAPP_ACCOUNT_DEFAULTS))
            self.clear_memory()
            self.problem = ""

    async def _sync(self) -> None:
        async with self._lock:
            session = self._session
            if self._running and session and session.allowed():
                return
            await self._stop_listener()
            self.problem = ""
            permissions = Permissions.read(self.slot) if self._running else None
            if not permissions:
                return
            factory = source_type()
            if factory is None:
                self.problem = UPDATE
                return
            try:
                device = self.slot.device()
                settings = load_settings()
                # A configured agent can reply even when the default chat cannot.
                text_ready = not text_chat_unavailable(settings) or any(
                    agent.text_provider
                    and not text_chat_unavailable(agent.text_settings(settings))
                    for agent in permissions.agents.values()
                )
                connection = connect(
                    device,
                    factory,
                    permissions,
                    text_ready=text_ready,
                )
                self.problem = connection.problem
                if connection.source is None:
                    return
                self._session = ChatSession(
                    device,
                    connection.source,
                    permissions,
                    connection.profiles,
                    self.slot,
                    self.requests,
                    text_chat_unavailable,
                )
                self._listener = asyncio.create_task(self._listen(self._session))
            except Exception:
                self.problem = FAILED

    def _start_welcome(self, session: ChatSession) -> None:
        if self.welcomes.pending and (not session.welcome_task or session.welcome_task.done()):
            session.welcome_task = asyncio.ensure_future(self._welcome(session))

    async def _welcome(self, session: ChatSession) -> None:
        access = session.permissions.access
        if not access or not session.allowed():
            return
        settings = load_settings()
        number, _ = access.route(session.device, settings.get(self.slot.key(NUMBER), ""))
        while self.welcomes.pending and session.allowed():
            await self.welcomes.deliver(
                session.source,
                session.allowed,
                session.permissions.owner_chat,
                session.permissions.guests,
                number,
                settings,
                media=supports_private_media(type(session.source)),
                text_unavailable=text_chat_unavailable,
            )

    async def _listen(self, session: ChatSession) -> None:
        background = []
        try:
            await session.restore()
            if not session.closed:
                self._start_welcome(session)
                if session.permissions.calls_enabled:
                    background.append(asyncio.create_task(listen_calls(session, self._engine)))
                await session.source.start(session.receive)
        except Exception:
            self.problem = FAILED
        finally:
            session.closed = True
            if session.welcome_task:
                background.append(session.welcome_task)
            for task in background:
                task.cancel()
            await asyncio.gather(*background, return_exceptions=True)
            await session.close()
            self._session = None
            self._listener = None

    async def stop(self) -> None:
        self._running = False
        self.requests.sync(None)
        self.welcomes.expire()
        self.welcomes = whatsapp_welcome.Welcomes()
        if self._session:
            self._session.closed = True
        if self._other:
            await self._other.stop()
        if self._verification:
            self._verification.cancel()
            await asyncio.gather(self._verification, return_exceptions=True)
        await asyncio.gather(*self._changes, return_exceptions=True)
        await self._sync()


@cache
def chat_service() -> WhatsAppChat:
    return WhatsAppChat()
