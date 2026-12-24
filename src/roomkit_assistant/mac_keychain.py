"""Change a macOS keychain entry that another copy of the app saved.

``keyring`` replaces an entry by deleting it and adding it again. macOS lets
only the program that created an entry delete it that way, even with the
keychain unlocked: the downloaded app cannot replace what a uv or pip install
saved (the program there is Python), nor Python 3.13 what 3.12 saved.

Updating the entry in place is allowed. It keeps its owner, so macOS may still
ask before this app reads it. An update to an empty value reports success and
changes nothing, so a removal deletes the entry through its reference, as
Apple's ``security`` tool can.

:func:`accounts_to_ask` tells beforehand which entries macOS will ask about.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes.util import find_library
from typing import Any

logger = logging.getLogger(__name__)

# errSecInvalidOwnerEdit: "Invalid attempt to change the owner of this item."
_INVALID_OWNER_EDIT = -25244
# userCanceledErr and errSecAuthFailed: Deny, or the wrong password, when macOS
# asks whether this app may read an entry.
_ACCESS_DENIED = (-128, -25293)
_OSStatus = ctypes.c_int32
_UNLOCKED = 1  # kSecUnlockStateStatus
_UTF8 = 0x08000100  # kCFStringEncodingUTF8


def owned_by_another_app(error: Exception) -> bool:
    """Whether *error*, from keyring, says that another program created the entry."""
    return _status(error) == _INVALID_OWNER_EDIT


def access_denied(error: Exception) -> bool:
    """Whether *error*, from keyring, says that the user did not allow the access."""
    return _status(error) in _ACCESS_DENIED


def update(service: str, account: str, value: str) -> bool:
    """Put *value*, not empty, in the existing entry. Its access rules stay as they are."""
    try:
        from keyring.backends.macOS import api

        data = value.encode("utf-8")
        create_data = _function("CoreFoundation", "CFDataCreate", ctypes.c_void_p)
        create_data.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long)
        change = api.create_query(
            kSecValueData=ctypes.c_void_p(create_data(None, data, len(data)))
        )
        update_item = _function("Security", "SecItemUpdate", ctypes.c_int32)
        update_item.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        return _succeeded("update", update_item(_entry(api, service, account), change))
    except (ImportError, OSError, AttributeError, ValueError):
        logger.warning("Cannot update a keychain entry in place", exc_info=True)
        return False


def delete(service: str, account: str) -> bool:
    """Remove the entry, whichever program created it."""
    try:
        from keyring.backends.macOS import api

        entry = ctypes.c_void_p()
        query = _entry(api, service, account, kSecReturnRef=True)
        status = api.SecItemCopyMatching(query, ctypes.byref(entry))
        if status == 0:
            delete_item = _function("Security", "SecKeychainItemDelete", ctypes.c_int32)
            delete_item.argtypes = (ctypes.c_void_p,)
            status = delete_item(entry)
        return _succeeded("remove", status)
    except (ImportError, OSError, AttributeError, ValueError):
        logger.warning("Cannot remove a keychain entry", exc_info=True)
        return False


def accounts_to_ask(service: str) -> list[str]:
    """The accounts of *service* that macOS will ask the user about before this app reads them.

    Asks nothing: with its windows off, macOS refuses at once what it would ask.
    Those windows are the process's: call this before anything else reads the
    keychain. None for a locked keychain, which macOS asks to unlock first.
    """
    try:
        from keyring.backends.macOS import api

        if not _unlocked():
            return []
        allow_windows = _function("Security", "SecKeychainSetUserInteractionAllowed", _OSStatus)
        allow_windows.argtypes = (ctypes.c_ubyte,)
        if allow_windows(False):
            return []
        try:
            return [name for name in _accounts(api, service) if not _readable(api, service, name)]
        finally:
            allow_windows(True)
    except (ImportError, OSError, AttributeError, ValueError):
        logger.warning("Cannot tell which keychain entries macOS will ask about", exc_info=True)
        return []


def _unlocked() -> bool:
    get_status = _function("Security", "SecKeychainGetStatus", _OSStatus)
    get_status.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    state = ctypes.c_uint32()
    return get_status(None, ctypes.byref(state)) == 0 and bool(state.value & _UNLOCKED)


def _accounts(api: Any, service: str) -> list[str]:
    """Every account saved under *service*: names alone, which macOS gives without asking."""
    found = ctypes.c_void_p()
    query = api.create_query(
        kSecClass=api.k_("kSecClassGenericPassword"),
        kSecAttrService=service,
        kSecMatchLimit=api.k_("kSecMatchLimitAll"),
        kSecReturnAttributes=True,
    )
    if api.SecItemCopyMatching(query, ctypes.byref(found)) or not found:
        return []
    count = _function("CoreFoundation", "CFArrayGetCount", ctypes.c_long)
    count.argtypes = (ctypes.c_void_p,)
    item = _function("CoreFoundation", "CFArrayGetValueAtIndex", ctypes.c_void_p)
    item.argtypes = (ctypes.c_void_p, ctypes.c_long)
    value = _function("CoreFoundation", "CFDictionaryGetValue", ctypes.c_void_p)
    value.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    names = (value(item(found, i), api.k_("kSecAttrAccount")) for i in range(count(found)))
    return sorted(text for name in names if name and (text := _text(name)))


def _text(cf_string: int) -> str:
    get = _function("CoreFoundation", "CFStringGetCString", ctypes.c_bool)
    get.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32)
    buffer = ctypes.create_string_buffer(1024)
    return buffer.value.decode() if get(cf_string, buffer, len(buffer), _UTF8) else ""


def _readable(api: Any, service: str, account: str) -> bool:
    data = ctypes.c_void_p()
    query = _entry(api, service, account, kSecReturnData=True)
    return bool(api.SecItemCopyMatching(query, ctypes.byref(data)) == 0)


def _status(error: Exception) -> object:
    """The macOS status in *error*: keyring raises its own error from the one that has it."""
    details = getattr(error.__cause__, "args", ())
    return details[0] if details else None


def _entry(api: Any, service: str, account: str, **more: Any) -> Any:
    return api.create_query(
        kSecClass=api.k_("kSecClassGenericPassword"),
        kSecAttrService=service,
        kSecAttrAccount=account,
        **more,
    )


def _function(library: str, name: str, returns: Any) -> Any:
    function = getattr(ctypes.CDLL(find_library(library)), name)
    function.restype = returns
    return function


def _succeeded(what: str, status: int) -> bool:
    if status:
        logger.warning("The keychain refused to %s another app's entry: %d", what, status)
    return status == 0
