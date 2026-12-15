"""Local contact sources and the owner's choice of a single phone destination."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from roomkit_assistant.phone_profiles import PhoneProfile

if TYPE_CHECKING:
    from roomkit_assistant.phone_tools import PhoneTools

LOOKUP = "whatsapp_find_contact"
MAX_MATCHES = 50
_NUMBER = re.compile(r"\+[1-9][0-9]{1,14}")
_EXTENSION = re.compile(r"[0-9]{1,12}")


def _normalize(value: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", value.casefold()) if not unicodedata.combining(c)
    )


def _clean(value: str) -> str:
    return " ".join(
        "".join(c for c in value if not unicodedata.category(c).startswith("C")).split()
    )


@dataclass(frozen=True)
class ContactSource:
    """Load once when needed, then search locally as the owner edits the name."""

    label: str
    search: Callable[[str], Iterable[tuple[str, str]]]
    load: Callable[[], Awaitable[None]] | None = None
    allowed: Callable[[], bool] | None = None

    def available(self) -> bool:
        return self.allowed is None or self.allowed()


def saved_contacts(directory: str) -> ContactSource:
    rows = []
    for line in directory.splitlines():
        name, sep, number = line.partition("=")
        if sep and (name := _clean(name)):
            rows.append((name, number.strip(), _normalize(name)))

    def search(query: str) -> Iterable[tuple[str, str]]:
        parts = _normalize(query).split()
        for name, number, key in rows:
            if parts and all(part in key for part in parts):
                yield name, number

    return ContactSource("Saved", search)


@dataclass(frozen=True)
class Contact:
    name: str
    number: str
    source: ContactSource | None = None

    def valid(self, extensions: bool) -> bool:
        return bool(
            _NUMBER.fullmatch(self.number)
            or (extensions and self.source is not None and _EXTENSION.fullmatch(self.number))
        )


@dataclass(frozen=True)
class PhoneRequest:
    action: Literal["dial", "transfer", "lookup", "send"]
    service: str
    query: str
    goal: str = ""
    profiles: tuple[PhoneProfile, ...] = ()
    sources: tuple[ContactSource, ...] = ()
    routes: tuple[str, ...] = ()
    fixed: Contact | None = None
    message: str = ""
    route_titles: dict[str, str] = field(default_factory=dict)

    def matches(self, query: str) -> list[Contact]:
        """Merge aliases by number. Different numbers for the same name stay distinct."""
        if self.fixed:
            return [self.fixed]
        query = query.strip()
        if not query:
            return []
        number = re.sub(r"[ ().-]", "", query)
        if _NUMBER.fullmatch(number):
            return [Contact("", number)]
        results: dict[str, Contact] = {}
        for source in self.sources:
            if not source.available():
                continue
            for name, number in source.search(query):
                contact = Contact(_clean(name), number, source)
                if contact.name and contact.valid(self.action != "send" and "sip" in self.routes):
                    results.setdefault(number, contact)
                if len(results) == MAX_MATCHES:
                    break
            if len(results) == MAX_MATCHES:
                break
        term = _normalize(query)
        return sorted(results.values(), key=lambda item: _normalize(item.name) != term)


@dataclass(frozen=True)
class PhoneChoice:
    contact: Contact
    profile: PhoneProfile | None = None
    service: str | None = None


class WhatsAppContacts:
    """Standalone lookups issue scoped references. Calling by name skips this tool."""

    definition = {
        "name": LOOKUP,
        "description": (
            "Find a WhatsApp contact by name only for an explicit standalone lookup. "
            "Pass the name directly to telephony_call or send_message for those actions. "
            "A standalone lookup returns a private contact reference and never dials."
        ),
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Name to find"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    }

    def __init__(self, phone: PhoneTools, device: Any) -> None:
        self._phone = phone
        self.source = ContactSource(
            "WhatsApp",
            lambda query: device.find_contacts(query),
            lambda: device.load_contacts(),
            lambda: phone.allowed(LOOKUP),
        )
        self._selected: dict[tuple[str, str], Contact] = {}

    async def handler(self, name: str, arguments: dict) -> str:
        from roomkit.core.exceptions import ToolRefusedError
        from roomkit.tools.context import current_tool_call

        call = current_tool_call()
        query = arguments.get("query")
        if (
            not call
            or not call.channel_id
            or not call.tool_call_id
            or set(arguments) != {"query"}
            or not isinstance(query, str)
            or not 1 <= len(query.strip()) <= 100
        ):
            raise ToolRefusedError("Use a contact name in the current conversation")
        selected = await self._phone.choose("lookup", query.strip())
        if not selected or not self._phone.allowed(LOOKUP):
            raise ToolRefusedError("No contact selected. Do not retry automatically.")
        ref = "wa-" + uuid4().hex
        self._selected[call.channel_id, ref] = selected.contact
        return json.dumps({"contact": ref})

    def selected(self, actor: str, ref: str) -> Contact | None:
        return self._selected.get((actor, ref))

    def close(self) -> None:
        self._selected.clear()
