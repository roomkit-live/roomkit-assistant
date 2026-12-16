"""The original WhatsApp link and an independent companion, one per role."""

from __future__ import annotations

from enum import Enum
from typing import Any

from roomkit_assistant import whatsapp_access as access
from roomkit_assistant.settings import WHATSAPP_ACCOUNT_DEFAULTS, load_setting

CALLS = "phone_whatsapp_enabled"


class Slot(Enum):
    PRIMARY = "whatsapp-personal"  # Existing links keep their original device directory.
    SECOND = "whatsapp-second"

    @property
    def other(self) -> Slot:
        return Slot.SECOND if self is Slot.PRIMARY else Slot.PRIMARY

    def key(self, name: str) -> str:
        return name if self is Slot.PRIMARY else name + "_second"

    def read(self, name: str) -> Any:
        return load_setting(self.key(name))

    def scoped(self, settings: dict) -> dict:
        values = {
            name: settings[self.key(name)]
            for name in WHATSAPP_ACCOUNT_DEFAULTS
            if self.key(name) in settings
        }
        values[access.SETTING] = self.raw(settings)
        return values

    def store(self, values: dict) -> dict:
        return {self.key(key): value for key, value in values.items()}

    def device(self) -> Any:
        from roomkit_assistant import phone_tools

        if self is Slot.PRIMARY:
            return phone_tools.whatsapp_device()
        return phone_tools.linked_device(self)

    def raw(self, settings: dict | None = None) -> str:
        default = "" if self is Slot.PRIMARY else access.UNASSIGNED
        raw = (
            self.read(access.SETTING)
            if settings is None
            else settings.get(self.key(access.SETTING), default)
        )
        if not isinstance(raw, str) or (not raw and self is Slot.SECOND):
            return access.UNASSIGNED
        return raw

    def role(self, settings: dict | None = None) -> str:
        raw = self.raw(settings)
        if raw == "":
            return "personal"
        grant = access.Access.read(raw)
        return grant.role if grant else ""

    def conflicts(self, settings: dict | None = None) -> bool:
        grant = access.Access.read(self.raw(settings))
        peer = access.Access.read(self.other.raw(settings))
        return bool(grant and peer and (grant.account == peer.account or grant.role == peer.role))

    def permits_personal(self, device: Any, expected: str) -> bool:
        return (
            self.raw() == expected
            and personal_slot() is self
            and access.personal(expected, device)
        )


def personal_slot(settings: dict | None = None) -> Slot | None:
    matches = [slot for slot in Slot if slot.role(settings) == "personal"]
    if len(matches) == 1 and not matches[0].conflicts(settings):
        return matches[0]
    return None


def alert_slot(settings: dict) -> Slot | None:
    """A configured assistant owns alerts even when offline or temporarily disabled."""
    for slot in Slot:
        if slot.role(settings) == "assistant":
            return None if slot.conflicts(settings) else slot
    return personal_slot(settings)
