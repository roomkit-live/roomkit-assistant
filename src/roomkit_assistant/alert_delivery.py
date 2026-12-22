"""Optional outputs for new local receipts. Restoring Activity never sends anything."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Signal

from roomkit_assistant import phone_tools, whatsapp_access
from roomkit_assistant.alert_channels import AlertStore, Channels
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.message_backends import WHATSAPP_MESSAGES, enabled_services
from roomkit_assistant.message_tools import MAX_TEXT
from roomkit_assistant.notifications import Notification
from roomkit_assistant.settings import load_settings
from roomkit_assistant.skill_tasks.model import grants, profile_settings
from roomkit_assistant.tool_catalog import disabled_tools
from roomkit_assistant.whatsapp_accounts import alert_slot

if TYPE_CHECKING:
    from roomkit_assistant.engine import Engine

logger = logging.getLogger(__name__)
_UNCONFIRMED = "WhatsApp unconfirmed · Check your phone"


def _route(device: Any, settings: dict) -> tuple[str, str, str]:
    """Resolve sender, recipient and consent together without a contact lookup."""
    if not (key := whatsapp_access.account_key(device)):
        return "", "", "Link WhatsApp in Communications."
    if not callable(getattr(device, "send_text", None)):
        return "", "", "Update the WhatsApp Personal provider."
    slot = alert_slot(settings)
    if slot is None:
        return "", "", "Review WhatsApp account roles in Communications."
    raw = slot.raw(settings)
    access = whatsapp_access.Access.read(raw)
    if raw != "" and (not access or access.account != key):
        return "", "", "Choose the linked account’s role in Communications."
    if access and access.role == "assistant":
        if (
            settings.get("whatsapp_enabled") is not True
            or settings.get(slot.key(whatsapp_access.ALERTS)) is not True
        ):
            return "", "", "Enable alerts to the verified owner in WhatsApp settings."
        number, fingerprint = access.route(
            device, settings.get(slot.key(whatsapp_access.NUMBER), "")
        )
        if not number:
            return "", "", "Verify your personal number in WhatsApp settings."
        label = f"from the assistant ••••{device.account[-4:]} to you ••••{number[-4:]}"
        return number, fingerprint, label
    if settings.get(slot.key(WHATSAPP_MESSAGES)) is not True:
        return "", "", "Enable WhatsApp messages in Communications."
    if "whatsapp" not in enabled_services(settings, disabled_tools(settings)):
        return "", "", "Enable WhatsApp and Send message in Communications."
    if access:
        _, key = access.route(device, "")
    return "+" + device.account, key, f"to your own account (••••{device.account[-4:]})"


def _alert_device(settings: dict) -> Any:
    slot = alert_slot(settings)
    if not slot:
        raise phone_tools.PhoneSetupError("Review WhatsApp account roles in Communications.")
    return slot.device()


def whatsapp_account() -> tuple[str, str]:
    """Inspect local configuration without connecting or requesting a contact list."""
    settings = load_settings()
    try:
        device = _alert_device(settings)
    except phone_tools.PhoneSetupError as exc:
        return "", str(exc)
    _, key, label = _route(device, settings)
    return key, label


def whatsapp_text(event: Notification) -> str:
    """One bounded plain text, preserving complete URLs."""
    summary = event.detail if event.reading else event.briefing
    body = f"RoomKit · {event.title}\n{summary}".strip()
    more = "\n\nMore in RoomKit → Activity."
    for label, url in event.links:
        entry = f"\n\n{label}\n{url}"
        if len(body + entry + more) > MAX_TEXT:
            return body[: MAX_TEXT - len(more)] + more
        body += entry
    return body[:MAX_TEXT]


def voice_engine() -> str:
    try:
        from PySide6.QtTextToSpeech import QTextToSpeech

        return next((key for key in QTextToSpeech.availableEngines() if key != "mock"), "")
    except (ImportError, OSError, RuntimeError):
        return ""


class AlertDelivery(QObject):
    desktop = Signal(str, str)
    status = Signal(object, str)

    def __init__(self, engine: Engine, silent_reason: Callable[[], str]) -> None:
        super().__init__()
        self._engine = engine
        self._silent_reason = silent_reason
        self._speech: Any = None
        self._sending: set[asyncio.Task[None]] = set()
        self._slot = asyncio.Lock()
        self._closed = False
        engine.state_changed.connect(self.silence)

    def silence(self) -> None:
        if self._speech is not None:
            self._speech.stop()

    def _announce(self, event: Notification) -> str:
        if reason := self._silent_reason():
            return f"Voice skipped · {reason}"
        if self._engine.state not in (EngineState.IDLE, EngineState.READY):
            return "Voice skipped · Session in progress"
        if self._speech is None:
            if not (name := voice_engine()):
                return "System voice unavailable"
            from PySide6.QtTextToSpeech import QTextToSpeech

            self._speech = QTextToSpeech(name, self)
        # Never read a calendar or web page aloud, or open the microphone.
        text = f"{event.title}. {event.reading}".strip()
        return "Voice requested" if self._speech.enqueue(text) >= 0 else "Voice unavailable"

    def deliver(self, store: AlertStore, event: Notification) -> None:
        if self._closed:
            return
        try:
            choices = store.channels(event.watch_id)
            if (choices.voice or choices.whatsapp) and not store.claim_delivery(
                event.watch_id, event.stamp, _UNCONFIRMED if choices.whatsapp else ""
            ):
                return
        except (OSError, sqlite3.Error):
            logger.warning("Could not read alert preferences. See Activity.")
            return
        if choices.desktop:
            if event.channel == "follow_up":
                self.desktop.emit("Follow-up matched", "See Activity → Events.")
            else:
                self.desktop.emit(
                    "Daily briefing ready" if event.briefing else "New search results",
                    "See Activity → Events for details.",
                )
        voice = ""
        if choices.voice:
            try:
                voice = self._announce(event)
            except Exception:
                voice = "System voice unavailable"
        if choices.whatsapp:
            task = asyncio.ensure_future(self._send(store, event, choices, voice))
            self._sending.add(task)
            task.add_done_callback(self._sending.discard)
            self.status.emit(event, " · ".join(filter(None, (voice, "WhatsApp pending"))))
        elif voice:
            self._report(store, event, voice, "")

    def _report(self, store: AlertStore, event: Notification, voice: str, message: str) -> None:
        status = " · ".join(filter(None, [voice, message]))
        try:
            store.note_delivery(event.watch_id, event.stamp, status)
        except (OSError, sqlite3.Error):
            logger.warning("Could not save alert delivery status")
        self.status.emit(event, status)

    async def _send(
        self, store: AlertStore, event: Notification, choices: Channels, voice: str
    ) -> None:
        def allowed() -> bool:
            if self._closed or not store.can_send(event.watch_id, event.stamp, choices):
                return False
            settings = load_settings()
            off = disabled_tools(settings)
            try:
                current, key, _ = _route(_alert_device(settings), settings)
            except phone_tools.PhoneSetupError:
                return False
            if not current or current != destination or key != choices.whatsapp:
                return False
            if event.skill:
                skills = grants(profile_settings(settings, event.profile_id))
                if (
                    not event.shareable
                    or event.skill not in skills
                    or not set(event.required) <= set(skills[event.skill])
                ):
                    return False
            elif "manage_watches" in off:
                return False
            return True

        message = _UNCONFIRMED
        try:
            async with self._slot:
                settings = load_settings()
                device = _alert_device(settings)
                destination, key, _ = _route(device, settings)
                if not destination or key != choices.whatsapp or not allowed():
                    message = "WhatsApp skipped · Check permissions and linked account"
                else:
                    result = await device.send_text(
                        destination, whatsapp_text(event), can_send=allowed
                    )
                    if result.success and result.provider_message_id:
                        if result.metadata.get("status") == "acknowledged":
                            message = "Accepted by WhatsApp"
                    elif result.error == "access_ended":
                        message = "WhatsApp skipped · Permission changed"
                    elif result.error in ("whatsapp_disconnected", "whatsapp_unavailable"):
                        message = "WhatsApp unavailable · Check the link"
        except phone_tools.PhoneSetupError:
            message = "WhatsApp skipped · Check permissions and linked account"
        except Exception as exc:
            logger.warning("WhatsApp alert unconfirmed (%s)", type(exc).__name__)
        self._report(store, event, voice, message)

    async def stop(self) -> None:
        self._closed = True
        self.silence()
        tasks = tuple(self._sending)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
