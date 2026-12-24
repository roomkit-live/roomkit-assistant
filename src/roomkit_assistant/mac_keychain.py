"""Change a macOS keychain entry that another copy of the app saved.

``keyring`` replaces an entry by deleting it and adding it again. macOS lets
only the program that created an entry delete it that way, even with the
keychain unlocked: the downloaded app cannot replace what a uv or pip install
saved (the program there is Python), nor Python 3.13 what 3.12 saved.

Updating the entry in place is allowed. It keeps its owner, so macOS may still
ask before this app reads it. An update to an empty value reports success and
changes nothing, so a removal deletes the entry through its reference, as
Apple's ``security`` tool can.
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
