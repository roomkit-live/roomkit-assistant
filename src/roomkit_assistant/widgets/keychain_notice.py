"""Before macOS asks for the saved keys one by one, say that it will, and why.

An entry that another copy of the app saved (a uv or pip install's, for the
downloaded app) belongs to that copy: macOS asks for the user's password once
per entry, in windows that all look the same. Unannounced, they read as a loop.
"""

from __future__ import annotations

import hashlib
import logging
from collections import Counter

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QMessageBox

from roomkit_assistant import mac_keychain
from roomkit_assistant.secret_store import NAMESPACE, SERVICE
from roomkit_assistant.widgets.settings.providers_page import PROVIDERS

logger = logging.getLogger(__name__)

# The keys last announced, hashed: said again once some are allowed, or new.
_ANNOUNCED = "room/keychain_announced"
_KINDS = {
    "google": "Google account",
    "microsoft": "Microsoft account",
    "whatsapp-private-memory": "WhatsApp memory",
    "mcp_server": "MCP servers",
    "mcp_oauth": "MCP servers",
    "cli_tool": "command-line tools",
}


def announce_keychain_questions() -> None:
    """Show the notice when macOS is about to ask, and wait for the user to read it."""
    accounts = mac_keychain.accounts_to_ask(SERVICE)
    settings = QSettings()
    announced = hashlib.sha256("\n".join(accounts).encode()).hexdigest() if accounts else ""
    if settings.value(_ANNOUNCED, "") == announced:
        return
    settings.setValue(_ANNOUNCED, announced)
    if accounts:
        logger.info("macOS will ask for %d saved keys", len(accounts))
        notice(accounts).exec()


def notice(accounts: list[str]) -> QMessageBox:
    several = len(accounts) > 1
    keys = Counter(_label(account) for account in accounts)
    names = ", ".join(f"{name} ({n})" if n > 1 else name for name, n in keys.items())
    box = QMessageBox()
    box.setIcon(QMessageBox.Information)
    box.setTextFormat(Qt.PlainText)
    box.setWindowTitle("Saved keys")
    times = (
        f"up to {len(accounts)} times, once for each saved key" if several else "for a saved key"
    )
    box.setText(f"macOS will ask for your Mac password {times}")
    box.setInformativeText(
        "Another copy of roomkit assistant saved these keys on this Mac. macOS asks "
        f"before this copy reads them: {names}.\n\n"
        "Type your Mac login password and click Always Allow"
        + (
            " in every window. They look the same, but each one is for another key."
            if several
            else "."
        )
        + " Some keys are asked for later, when you open Settings or use an account.\n\n"
        "If you click Allow or Deny, macOS asks for that key again the next time you "
        "open the app. Your keys stay saved."
    )
    box.addButton("Continue", QMessageBox.AcceptRole)
    return box


def _label(account: str) -> str:
    """What the entry *account* holds, in words: never an identifier."""
    if account.startswith("roomkit-auth:"):
        return "ChatGPT sign-in"
    kind, _, rest = account.removeprefix(f"{NAMESPACE}:").partition(":")
    if kind == "settings":
        names = {key: name for key, name, _use in PROVIDERS}
        plain = rest.removesuffix("_api_key").replace("_", " ").capitalize()
        return names.get(rest, plain)
    # The second WhatsApp account's entry ends in "_second".
    return _KINDS.get(kind.removesuffix("_second"), "other keys")
