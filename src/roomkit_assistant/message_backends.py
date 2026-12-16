"""Outbound messaging services. Build only those enabled for a personal session."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from roomkit_assistant.message_tools import SEND, MessageBackend, SendStatus
from roomkit_assistant.settings import load_setting
from roomkit_assistant.whatsapp_accounts import personal_slot

if TYPE_CHECKING:
    from roomkit_assistant.phone_tools import PhoneTools

WHATSAPP_MESSAGES = "phone_whatsapp_messages_enabled"


@dataclass(frozen=True)
class MessageService:
    setting: str
    build: Callable[[PhoneTools], MessageBackend | None]


def _whatsapp(phone: PhoneTools) -> MessageBackend | None:
    from roomkit_assistant.phone_tools import PhoneSetupError

    device = phone.whatsapp
    slot = phone.whatsapp_slot
    if device is None or slot is None:
        return None
    if not callable(getattr(device, "send_text", None)):
        raise PhoneSetupError("Update the WhatsApp Personal provider to send messages.")

    async def send(number: str, text: str, allowed: Callable[[], bool]) -> SendStatus:
        result = await device.send_text(number, text, can_send=allowed)
        if result.success and result.provider_message_id:
            status = result.metadata.get("status")
            if status == "acknowledged":
                return SendStatus.ACCEPTED
            if status == "acknowledged_partial":
                return SendStatus.PARTIAL
        return {
            "access_ended": SendStatus.ACCESS_ENDED,
            "whatsapp_disconnected": SendStatus.UNAVAILABLE,
            "whatsapp_unavailable": SendStatus.UNAVAILABLE,
            "whatsapp_rejected": SendStatus.REJECTED,
        }.get(result.error or "", SendStatus.UNCONFIRMED)

    return MessageBackend(
        "WhatsApp",
        device.label,
        lambda: (
            load_setting("whatsapp_enabled") is True
            and slot.read(WHATSAPP_MESSAGES) is True
            and slot.permits_personal(device, phone.whatsapp_grant)
        ),
        send,
    )


SERVICES = {"whatsapp": MessageService(WHATSAPP_MESSAGES, _whatsapp)}


def enabled_services(settings: dict, off: frozenset[str]) -> dict[str, MessageService]:
    if SEND in off:
        return {}
    enabled = {}
    for key, spec in SERVICES.items():
        name = spec.setting
        if key == "whatsapp":
            slot = personal_slot(settings)
            if slot is None or settings.get("whatsapp_enabled", True) is not True:
                continue
            name = slot.key(name)
        if settings.get(name) is True:
            enabled[key] = spec
    return enabled
