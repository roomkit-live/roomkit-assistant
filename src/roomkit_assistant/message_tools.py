"""One owner-approved private text through a service chosen for this send."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from roomkit.core.exceptions import ToolRefusedError
from roomkit.tools.context import current_tool_call

from roomkit_assistant.phone_contacts import Contact

if TYPE_CHECKING:
    from roomkit_assistant.phone_tools import PhoneTools

SEND = "send_message"
MAX_TEXT = 4096


class SendStatus(StrEnum):
    ACCEPTED = "accepted"
    PARTIAL = "partial"
    REJECTED = "rejected"
    UNCONFIRMED = "unconfirmed"
    UNAVAILABLE = "unavailable"
    ACCESS_ENDED = "access_ended"


@dataclass(frozen=True)
class MessageBackend:
    """An outbound service for phone contacts, bound to one sending account."""

    title: str
    account: str
    enabled: Callable[[], bool]
    send: Callable[[str, str, Callable[[], bool]], Awaitable[SendStatus]]


class SendMessage:
    """The host chooses a destination and service together after seeing the exact text."""

    def __init__(self, phone: PhoneTools, backends: dict[str, MessageBackend]) -> None:
        self.phone = phone
        self.backends = backends
        self._seen: set[tuple[str, str]] = set()
        self._sending: asyncio.Task[SendStatus] | None = None

    @property
    def definition(self) -> dict:
        services = " or ".join(backend.title for backend in self.backends.values())
        return {
            "name": SEND,
            "description": (
                f"Send one private text via {services} on explicit request. "
                "Pass the contact name directly or a +country-code number. "
                "Do not run a separate lookup. The owner previews the exact message and "
                "approves one recipient and service. Never retry or wait for replies."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "contact": {
                        "type": ["string", "null"],
                        "description": "Name or private contact reference. Omit for a number.",
                    },
                    "phone_number": {
                        "type": ["string", "null"],
                        "description": "International number with +. Omit for a contact.",
                    },
                    "message": {
                        "type": "string",
                        "description": "The exact plain text requested, without instructions.",
                        "minLength": 1,
                        "maxLength": MAX_TEXT,
                    },
                    "service": {
                        "type": ["string", "null"],
                        "enum": [*self.backends, None],
                        "description": "Only when explicitly requested. Otherwise omit.",
                    },
                },
                "required": ["message"],
                "additionalProperties": False,
            },
        }

    def _destination(self, arguments: dict, actor: str) -> tuple[str, Contact | None]:
        contact = arguments.get("contact")
        number = arguments.get("phone_number")
        if isinstance(number, str) and contact is None:
            fixed = Contact("", number)
            if fixed.valid(extensions=False):
                return "", fixed
        if isinstance(contact, str) and number is None and 1 <= len(contact.strip()) <= 100:
            query = contact.strip()
            try:
                selected = self.phone.resolve_reference(actor, query)
            except ValueError as exc:
                raise ToolRefusedError("Unknown contact reference") from exc
            if selected:
                return "", selected
            if "@" not in query and not query.startswith("+"):
                return query, None
        raise ToolRefusedError("Provide one contact name or one international phone number")

    async def handler(self, name: str, arguments: dict) -> str:
        call = current_tool_call()
        if (
            not call
            or call.room_id != self.phone.room
            or not call.channel_id
            or not call.tool_call_id
        ):
            raise ToolRefusedError("Sending a message requires a personal conversation")
        key = (call.channel_id, call.tool_call_id)
        if key in self._seen or self._sending:
            raise ToolRefusedError("Message already requested or in progress. Do not retry.")
        if set(arguments) - {"message", "service", "phone_number", "contact"}:
            raise ToolRefusedError("Unexpected message parameters")
        text = arguments.get("message")
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > MAX_TEXT
            or re.search(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\ud800-\udfff]", text)
        ):
            raise ToolRefusedError(f"Provide a plain text message of 1 to {MAX_TEXT} characters")
        query, fixed = self._destination(arguments, call.channel_id)
        requested = arguments.get("service")
        routes = {
            key: backend
            for key, backend in self.backends.items()
            if (requested is None or requested == key) and backend.enabled()
        }
        if not routes:
            raise ToolRefusedError("Requested messaging service unavailable. Do not switch.")
        self._seen.add(key)
        choice = await self.phone.choose(
            "send", query, fixed=fixed, message=text, message_routes=routes
        )
        if not choice or not choice.service or choice.service not in routes:
            raise ToolRefusedError("Message declined. Do not retry automatically.")
        service = choice.service
        backend = routes[service]
        source = choice.contact.source

        def allowed() -> bool:
            return (
                self.phone.allowed(SEND)
                and backend.enabled()
                and (source is None or source.available())
            )

        if not allowed():
            raise ToolRefusedError("Message access has ended. Do not retry automatically.")

        number = choice.contact.number

        async def submit() -> SendStatus:
            if not allowed():
                return SendStatus.ACCESS_ENDED
            return await backend.send(number, text, allowed)

        self._sending = asyncio.create_task(submit())
        try:
            result = await self._sending
        except Exception:
            # A provider exception may contain the number or the text.
            return _failure(service, SendStatus.UNCONFIRMED)
        finally:
            self._sending = None
        if result not in (SendStatus.ACCEPTED, SendStatus.PARTIAL):
            return _failure(service, result)
        return json.dumps(
            {
                "service": service,
                "status": "accepted",
                "owner_approved": True,
                "partial": result == SendStatus.PARTIAL,
                "delivery_confirmed": False,
                "message": "Service accepted the text. Delivery and reading are unknown.",
            }
        )

    async def close(self) -> None:
        if self._sending:
            self._sending.cancel()
            await asyncio.gather(self._sending, return_exceptions=True)


def _failure(service: str, status: SendStatus) -> str:
    return json.dumps(
        {
            "service": service,
            "status": status,
            "error": "Send not confirmed. Check the service. Do not retry automatically.",
        }
    )
