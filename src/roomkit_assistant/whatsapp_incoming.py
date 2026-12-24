"""Route authenticated offers to the right WhatsApp inbox and supervise pickup."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from roomkit.providers.ai import AIMessage
from roomkit.sources import SourceStatus

from roomkit_assistant import whatsapp_agents, whatsapp_calls
from roomkit_assistant.settings import load_settings
from roomkit_assistant.whatsapp_access import (
    Owner,
    OwnerChat,
    PrivateChat,
    Sender,
)

if TYPE_CHECKING:
    from roomkit_assistant.whatsapp_session import ChatSession


logger = logging.getLogger(__name__)
# About how long a phone rings.
_REPLY_WAIT_SECONDS = 30.0


@dataclass(frozen=True)
class _Caller:
    address: str
    chat: PrivateChat
    lock: asyncio.Lock
    history: deque[AIMessage]


async def listen_calls(session: ChatSession, engine: Any) -> None:
    access = session.permissions.access
    if not session.permissions.calls_enabled or not access or not access.owner:
        return
    factory = whatsapp_calls.backend()
    if factory is None:
        session.call_problem = whatsapp_calls.UPDATE
        return
    while not session.closed:
        stage = "listener"
        try:
            line = factory(session.device)
            try:
                if caller := await _wait_for_call(session, line, access.owner):
                    stage = "call"
                    try:
                        # The phone rings while the assistant finishes a written reply.
                        async with asyncio.timeout(_REPLY_WAIT_SECONDS):
                            await caller.lock.acquire()
                    except TimeoutError:
                        logger.warning("WhatsApp inbound missed=replying")
                        session.call_problem = whatsapp_calls.MISSED
                        continue
                    try:
                        logger.info("WhatsApp inbound authorized, preparing voice")
                        await _take_call(session, engine, line, caller)
                    finally:
                        caller.lock.release()
            finally:
                session.calls_ready = False
                await line.close()
        except Exception:
            # Never surface a caller address, signaling data or provider error.
            if not session.call_problem or stage == "call":
                logger.warning("WhatsApp inbound failed stage=%s", stage)
            session.call_problem = (
                whatsapp_calls.LISTENER_FAILED if stage == "listener" else whatsapp_calls.FAILED
            )
            await asyncio.sleep(0.5)


def _caller(session: ChatSession, address: str, owner: Owner) -> _Caller | None:
    sender = Sender.from_caller(address)
    if not sender:
        logger.info("WhatsApp inbound ignored=invalid_address")
        return None
    if owner.matches(sender):
        chat = session.permissions.owner_chat
        if chat and chat.incoming_calls:
            return _Caller(address, chat, session.owner_lock, session.history)
        return None
    if session.guests and (guest := session.guests.policy.match(sender)):
        private = session.guests.policy.chat_for(guest)
        if private.incoming_calls:
            inbox = session.guests.inbox(guest)
            return _Caller(address, private, inbox.lock, inbox.history)
        return None
    known = owner.lid if sender.lid else owner.phone
    logger.info(
        "WhatsApp inbound ignored=%s address=%s",
        "not_owner" if known else "unverified_address_type",
        "lid" if sender.lid else "phone",
    )
    return None


async def _wait_for_call(session: ChatSession, line: Any, owner: Owner) -> _Caller | None:
    while not session.closed:
        await asyncio.sleep(0.1)
        if session.source.status != SourceStatus.CONNECTED:
            session.calls_ready = False
            continue
        caller = line.poll_incoming()
        session.calls_ready = True
        if session.call_problem == whatsapp_calls.LISTENER_FAILED:
            session.call_problem = ""
        if not isinstance(caller, str) or not caller:
            continue
        if session.check or not session.allowed():
            logger.info("WhatsApp inbound ignored=access_changed")
            continue
        target = _caller(session, caller, owner)
        if target:
            return target
    return None


async def _take_call(session: ChatSession, engine: Any, line: Any, caller: _Caller) -> None:
    generation = session.generation
    guest = not isinstance(caller.chat, OwnerChat)

    def active() -> bool:
        return (
            (guest or generation == session.generation)
            and session.check is None
            and session.source.status == SourceStatus.CONNECTED
            and session.allowed()
        )

    if not active():
        return
    try:
        settings, chat = whatsapp_agents.private(load_settings(), caller.chat, call=True)
    except whatsapp_agents.UnavailableError:
        session.call_problem = whatsapp_agents.MISSING
        return
    if guest and (problem := whatsapp_calls.guest_problem(settings)):
        logger.warning("WhatsApp inbound refused=guest_voice")
        session.call_problem = problem
        return
    session.call_problem = ""
    call = session.call = whatsapp_calls.Call(guest=guest)
    task = asyncio.create_task(
        call.run(
            line,
            caller.address,
            engine,
            settings,
            chat,
            list(caller.history),
            active,
            lambda body: session.source.send_text(caller.address, body),
        )
    )
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=0.5)
            if not active():
                return
        await task
        if active() and (exchanges := call.exchanges()):
            caller.history.extend(exchanges)
            if guest:
                return
            await session.save_call_history(generation)
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        session.call = None
