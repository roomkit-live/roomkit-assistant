"""Keep a long secret in several entries of the Windows Credential Manager.

An entry there holds 2560 bytes, 1280 characters of the UTF-16 ``keyring``
writes. The accounts of Google and Microsoft and the tokens of many MCP
servers are longer: Windows refused them. A leaf, no Qt.

A long value is cut into parts, each an entry of its own, and the main entry
says how many there are. A new value goes into the set of parts not in use, so
that the old one stays whole until the main entry names the new set.
"""

from __future__ import annotations

import hashlib
import itertools
import re
from typing import Any

# The most one entry holds, in UTF-16 code units (CRED_MAX_CREDENTIAL_BLOB_SIZE, 5 * 512 bytes).
LIMIT = 1280
_MARK = "roomkit-split:"
_MAIN = re.compile(re.escape(_MARK) + r"([ab]):(\d{1,4}):([0-9a-f]{64})")
_SETS = ("a", "b")


class IncompleteSecretError(RuntimeError):
    """The parts of a value are not those its main entry names."""


class SplitKeyring:
    """``keyring``'s three functions, with no limit on the length of a value."""

    def __init__(self, keyring: Any, limit: int = LIMIT) -> None:
        self._keyring = keyring
        self._limit = limit
        self.errors = getattr(keyring, "errors", None)

    def get_password(self, service: str, account: str) -> str | None:
        value: str | None = self._keyring.get_password(service, account)
        main = _MAIN.fullmatch(value or "")
        if main is None:
            return value
        parts = [
            self._keyring.get_password(service, _part(account, main[1], index))
            for index in range(int(main[2]))
        ]
        whole = "".join(part or "" for part in parts)
        if _digest(whole) != main[3]:
            raise IncompleteSecretError("part of this entry is missing. Save it again")
        return whole

    def set_password(self, service: str, account: str, value: str) -> None:
        used, count = self._in_use(service, account)
        parts = _cut(value, self._limit)
        if len(parts) == 1 and not value.startswith(_MARK):
            self._keyring.set_password(service, account, value)
            self._drop_all(service, account, count)
            return
        spare = "a" if used != "a" else "b"
        try:
            for index, part in enumerate(parts):
                self._keyring.set_password(service, _part(account, spare, index), part)
            self._keyring.set_password(
                service, account, f"{_MARK}{spare}:{len(parts)}:{_digest(value)}"
            )
        except Exception:
            self._drop(service, account, spare)
            raise
        self._drop(service, account, spare, len(parts))
        self._drop(service, account, "b" if spare == "a" else "a", 0, count)

    def delete_password(self, service: str, account: str) -> None:
        _, count = self._in_use(service, account)
        self._keyring.delete_password(service, account)
        self._drop_all(service, account, count)

    def _in_use(self, service: str, account: str) -> tuple[str, int]:
        """The set of parts the main entry names, and how many it holds."""
        main = _MAIN.fullmatch(self._keyring.get_password(service, account) or "")
        return (main[1], int(main[2])) if main else ("", 0)

    def _drop_all(self, service: str, account: str, count: int) -> None:
        for name in _SETS:
            self._drop(service, account, name, 0, count)

    def _drop(self, service: str, account: str, name: str, start: int = 0, count: int = 0) -> None:
        """Remove the parts of a set from *start* on, at least up to *count*: one may have
        been removed by hand. The last goes first, so a removal cut short leaves no gap."""
        found = []
        for index in itertools.count(start):
            if self._keyring.get_password(service, _part(account, name, index)) is not None:
                found.append(index)
            elif index >= count:
                break
        for index in reversed(found):
            self._keyring.delete_password(service, _part(account, name, index))


def _part(account: str, name: str, index: int) -> str:
    return f"{account}#{name}{index}"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()


def _cut(value: str, limit: int) -> list[str]:
    """Pieces of at most *limit* UTF-16 code units, never inside a character."""
    raw = value.encode("utf-16-le", "surrogatepass")
    parts, start = [], 0
    while start < len(raw):
        end = min(start + 2 * limit, len(raw))
        if end < len(raw) and 0xDC <= raw[end + 1] <= 0xDF:
            end -= 2
        parts.append(raw[start:end].decode("utf-16-le", "surrogatepass"))
        start = end
    return parts or [""]
