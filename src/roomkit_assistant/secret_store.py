"""Secure secret storage with a QSettings fallback.

The primary backend is the platform keyring exposed by the ``keyring``
package: macOS Keychain, Windows Credential Manager, or Linux Secret Service
when available.  If no keyring backend is usable, values fall back to QSettings
under an encoded namespace so callers can keep using one API.
"""

from __future__ import annotations

import base64
import logging
import secrets
import sys
from typing import Any

from PySide6.QtCore import QSettings

from roomkit_assistant import mac_keychain
from roomkit_assistant.split_keyring import SplitKeyring

logger = logging.getLogger(__name__)

# The keyring entry of a secret: service SERVICE, account "<NAMESPACE>:<name>".
# RoomKit UI (until 0.5.0) used others: former_name moves its entries.
SERVICE = "roomkit assistant"
NAMESPACE = "roomkit-assistant"
FALLBACK_PREFIX = "room/secrets"
_DEFAULT_KEYRING = object()


class SecretStore:
    """Store secrets in the OS keyring, falling back to QSettings when needed."""

    def __init__(
        self,
        *,
        service: str = SERVICE,
        namespace: str = NAMESPACE,
        qsettings: QSettings | None = None,
        keyring_backend: Any = _DEFAULT_KEYRING,
    ) -> None:
        self._service = service
        self._namespace = namespace
        self._qs = qsettings or QSettings()
        self._keyring = _load_keyring() if keyring_backend is _DEFAULT_KEYRING else keyring_backend
        self._fallback_reason: str | None = None
        # Secrets the keyring would not give: an empty value read for one of
        # them says nothing about it (see delete_secret).
        self._unread: set[str] = set()
        # Those of them the user denied.  macOS asks again at every read, and
        # the settings are read many times: not before the next start.
        self._denied: set[str] = set()
        # Values already read for get_secret(remember=True).
        self._remembered: dict[str, str] = {}
        if self._keyring is None:
            self._fallback_reason = "keyring package is unavailable"

    @property
    def is_secure(self) -> bool:
        """Return True while the keyring backend is available and has not failed."""
        return self._keyring is not None and self._fallback_reason is None

    @property
    def refused_reads(self) -> bool:
        """Whether a secret could not be read: it reads as empty, and is kept."""
        return bool(self._unread)

    @property
    def backend_name(self) -> str:
        """Return the active storage family: ``keyring`` or ``qsettings``."""
        return "keyring" if self.is_secure else "qsettings"

    @property
    def fallback_reason(self) -> str | None:
        """Return why QSettings fallback is active, if known."""
        return self._fallback_reason

    def get_secret(self, name: str, default: str = "", *, remember: bool = False) -> str:
        """Return a stored secret or *default* when no value exists.

        *remember* asks the keyring for a value once per process: when the user
        answers Allow and not Always Allow, macOS asks again at every read.
        For what only this app's settings change, not for a token that another
        copy of the app may renew.

        A fallback copy wins over the keyring: one only exists when the last
        write could not reach the keyring (a successful write removes it), so
        any keyring copy is older — reading it first would bring back a value
        the user replaced while the keyring was locked.
        """
        fallback = self._qs.value(self._fallback_key(name), None)
        if fallback is not None:
            self._migrate_fallback(name, str(fallback))
            return str(fallback)

        if remember and name in self._remembered:
            return self._remembered[name]
        value = self._get_from_keyring(name)
        if value is None:
            return default
        if remember:
            self._remembered[name] = value
        return value

    def _migrate_fallback(self, name: str, value: str) -> None:
        """Move a fallback copy into the keyring once it accepts writes again.

        Only tried while the keyring has not failed in this process, so a
        locked keyring is not asked to unlock on every read.
        """
        if self._keyring is None or self._fallback_reason is not None:
            return
        if self._set_in_keyring(name, value):
            self._remembered[name] = value
            self._qs.remove(self._fallback_key(name))
            self._qs.sync()

    def encryption_key(self, name: str, *, create: bool) -> bytes:
        """Read or initialize a 256-bit key. Never use the settings fallback for it."""
        value = self._get_from_keyring(name)
        if value is None:
            if not create or name in self._unread or self._keyring is None:
                raise RuntimeError("Keyring unavailable")
            value = secrets.token_hex(32)
            if not self._set_in_keyring(name, value) or self._get_from_keyring(name) != value:
                raise RuntimeError("Keyring unavailable")
        key = bytes.fromhex(value)
        if len(key) != 32:
            raise ValueError("Invalid encryption key")
        return key

    def read_private(self, name: str) -> str | None:
        """Read a credential that must never be copied to the settings fallback.

        The error's text, here and in :meth:`write_private`, can be shown.
        """
        value = self._get_from_keyring(name)
        if self._keyring is None or name in self._unread:
            raise self._refused(name)
        return value

    def write_private(self, name: str, value: str | None) -> None:
        """Store or remove a keyring-only credential and verify the change."""
        self._denied.discard(name)  # the user asked for this change: macOS may ask again
        reason = ""
        if value is None:
            reason = self._delete_from_keyring(name)
        elif not self._set_in_keyring(name, value):
            raise self._refused(name)
        if self.read_private(name) != value:
            raise self._refused(name, reason)

    def _refused(self, name: str, reason: str = "") -> RuntimeError:
        """Log what the keyring answered, and say it in words the user can act on."""
        reason = reason or self._fallback_reason or "the change was not kept"
        logger.warning("The keyring refused %r: %s", name, reason)
        if self._keyring is None or reason.startswith("NoKeyringError"):
            return RuntimeError("No system keyring is available.")
        if reason.startswith("KeyringLocked"):
            return RuntimeError("Unlock your system keyring and allow access when asked.")
        return RuntimeError(f"The system keyring refused: {reason}")

    def set_secret(self, name: str, value: str) -> None:
        """Store *value* for *name*.

        Empty strings are valid values.  Call :meth:`delete_secret` to remove a
        secret.
        """
        self._unread.discard(name)
        self._denied.discard(name)
        if self._set_in_keyring(name, value):
            self._remembered[name] = value
            self._qs.remove(self._fallback_key(name))
            self._qs.sync()
            return

        self._qs.setValue(self._fallback_key(name), value)
        self._qs.sync()
        logger.warning("Secret %r stored in QSettings fallback: %s", name, self._fallback_reason)

    def delete_secret(self, name: str) -> None:
        """Remove *name* from both keyring and fallback storage.

        Not one the keyring refused to read in this process (macOS, when the
        user denies access): Settings showed it empty, and saving them would
        delete a key the user never saw.  It is kept until it can be read.
        """
        if name in self._unread:
            logger.warning("Secret %r kept: the keyring refused to read it", name)
            return
        self._remembered.pop(name, None)
        self._delete_from_keyring(name)
        self._qs.remove(self._fallback_key(name))
        self._qs.sync()

    def _account(self, name: str) -> str:
        return f"{self._namespace}:{name}"

    def _fallback_key(self, name: str) -> str:
        return fallback_key(self._account(name))

    def _get_from_keyring(self, name: str) -> str | None:
        if self._keyring is None or name in self._denied:
            return None
        try:
            value = self._keyring.get_password(self._service, self._account(name))
        except Exception as exc:
            self._unread.add(name)
            if mac_keychain.access_denied(exc):
                self._denied.add(name)
            self._mark_fallback(exc)
            return None
        self._unread.discard(name)
        return str(value) if value is not None else None

    def _set_in_keyring(self, name: str, value: str) -> bool:
        if self._keyring is None:
            return False
        try:
            self._keyring.set_password(self._service, self._account(name), value)
        except Exception as exc:
            if not self._change_foreign(name, value, exc):
                self._mark_fallback(exc)
                return False
        self._fallback_reason = None
        return True

    def _delete_from_keyring(self, name: str) -> str:
        """Remove an entry. Returns what the keyring answered if it did not, or
        if there was none."""
        if self._keyring is None:
            return ""
        try:
            self._keyring.delete_password(self._service, self._account(name))
        except Exception as exc:
            if self._change_foreign(name, "", exc):
                return ""
            logger.debug("SecretStore keyring delete failed for %r: %s", name, exc)
            return _describe(exc)
        return ""

    def _change_foreign(self, name: str, value: str, error: Exception) -> bool:
        """Change a macOS entry keyring may not delete, as another program saved it.

        An empty *value* removes it: the keychain does not empty an entry in place.
        """
        if not mac_keychain.owned_by_another_app(error):
            return False
        account = self._account(name)
        if value:
            return mac_keychain.update(self._service, account, value)
        return mac_keychain.delete(self._service, account)

    def _mark_fallback(self, exc: Exception) -> None:
        self._fallback_reason = _describe(exc)
        logger.debug("SecretStore keyring backend unavailable", exc_info=True)


def _describe(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


def fallback_key(account: str) -> str:
    """The QSettings key a secret's fallback copy is kept under."""
    token = base64.urlsafe_b64encode(account.encode("utf-8")).decode("ascii").rstrip("=")
    return f"{FALLBACK_PREFIX}/{token}"


def fallback_account(key: str) -> str | None:
    """The account a fallback key was made from (:func:`fallback_key`), or None."""
    prefix = f"{FALLBACK_PREFIX}/"
    if not key.startswith(prefix):
        return None
    token = key[len(prefix) :]
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        return raw.decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


_default_store: SecretStore | None = None


def get_secret_store() -> SecretStore:
    """Return the process-wide default secret store."""
    global _default_store
    if _default_store is None:
        _default_store = SecretStore()
    return _default_store


def reset_secret_store_for_tests() -> None:
    """Clear the process-wide store singleton."""
    global _default_store
    _default_store = None


def set_secret_store_for_tests(store: SecretStore | None) -> None:
    """Replace the process-wide store singleton for tests."""
    global _default_store
    _default_store = store


def _load_keyring() -> Any | None:
    try:
        # A visible import lets PyInstaller bundle keyring's backends and entry points.
        import keyring
    except ImportError:
        return None
    return SplitKeyring(keyring) if sys.platform == "win32" else keyring
