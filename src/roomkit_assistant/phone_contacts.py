"""Local contact sources and the owner's choice of a single phone destination."""

from __future__ import annotations

import csv
import json
import re
import unicodedata
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from io import StringIO
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from roomkit_assistant.phone_profiles import PhoneProfile

if TYPE_CHECKING:
    from roomkit_assistant.phone_tools import PhoneTools

LOOKUP = "whatsapp_find_contact"
MAX_MATCHES = 50
_NUMBER = re.compile(r"\+[1-9][0-9]{1,14}")
_EXTENSION = re.compile(r"[0-9]{1,12}")


def compact_number(value: str) -> str:
    return re.sub(r"[ ().-]", "", value)


def valid_number(number: str, *, extensions: bool) -> bool:
    return bool(_NUMBER.fullmatch(number) or (extensions and _EXTENSION.fullmatch(number)))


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


def _saved_rows(directory: str) -> Iterable[tuple[str, str]]:
    for line in directory.splitlines():
        name, sep, number = line.partition("=")
        if sep and (name := _clean(name)):
            yield name, number.strip()


@dataclass
class ContactImport:
    lines: list[str] = field(default_factory=list)
    duplicates: int = 0
    invalid: list[int] = field(default_factory=list)


def preview_contacts_csv(text: str, directory: str) -> ContactImport:
    """Parse a two-column CSV without replacing contacts or merging distinct numbers."""
    result = ContactImport()
    seen = {(name.casefold(), compact_number(number)) for name, number in _saved_rows(directory)}
    reader = csv.reader(
        StringIO(text.lstrip("\ufeff")), delimiter=";", skipinitialspace=True, strict=True
    )
    first = True
    for fields in reader:
        if not fields or (len(fields) == 1 and not fields[0].strip()):
            continue
        if first:
            first = False
            header = [_normalize(field.strip()) for field in fields]
            if (
                len(header) == 2
                and header[0] in ("nom", "name")
                and header[1] in ("tel", "telephone", "phone", "phone number")
            ):
                continue
        if len(fields) != 2 or any(len(value.splitlines()) > 1 for value in fields):
            result.invalid.append(reader.line_num)
            continue
        name, number = _clean(fields[0]), compact_number(fields[1].strip())
        if not name or "=" in name or not valid_number(number, extensions=True):
            result.invalid.append(reader.line_num)
            continue
        key = name.casefold(), number
        if key in seen:
            result.duplicates += 1
            continue
        seen.add(key)
        result.lines.append(f"{name} = {number}")
    return result


def saved_contacts(directory: str) -> ContactSource:
    rows = [(name, number, _normalize(name)) for name, number in _saved_rows(directory)]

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
        return valid_number(self.number, extensions=extensions and self.source is not None)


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
        number = compact_number(query)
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
