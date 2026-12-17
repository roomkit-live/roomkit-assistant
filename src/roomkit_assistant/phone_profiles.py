"""Project the shared agent library onto outgoing calls and import older phone profiles."""

from __future__ import annotations

import json
from dataclasses import dataclass
from uuid import NAMESPACE_URL, uuid5

from PySide6.QtCore import QSettings

from roomkit_assistant.agent_profiles import (
    CONVERSATION,
    LIBRARY_ERROR,
    VOICE_KEYS,
    AgentLibrary,
    AgentProfile,
)
from roomkit_assistant.settings import PHONE_INSTRUCTION_LIMIT

_LEGACY = ("phone_instructions", "phone_profiles", "phone_profile")


@dataclass(frozen=True)
class PhoneProfile:
    name: str = ""
    provider: str = ""
    model: str = ""
    voice: str = ""
    instructions: str = ""

    def apply(self, settings: dict) -> dict:
        if not self.provider:
            return dict(settings)
        model, voice = VOICE_KEYS[self.provider]
        return {
            **settings,
            "conversation_mode": "realtime",
            "provider": self.provider,
            model: self.model,
            voice: self.voice,
        }


def _import_legacy(settings: dict) -> tuple[AgentLibrary, str]:
    """Translate names once. Repeating an interrupted migration produces the same IDs."""
    selected = settings.get("phone_profile", "")
    default = CONVERSATION if selected == "" else "missing"
    profiles = [
        AgentProfile(
            id=CONVERSATION,
            name="Conversation",
            call_instructions=settings.get("phone_instructions", ""),
        )
    ]
    try:
        rows = json.loads(settings.get("phone_profiles", "[]"))
        if not isinstance(rows, list):
            raise ValueError
        for row in rows:
            legacy = PhoneProfile(**row)
            if not all(isinstance(value, str) for value in vars(legacy).values()):
                raise ValueError
            key = uuid5(NAMESPACE_URL, f"roomkit-assistant/phone/{legacy.name}").hex
            profiles.append(
                AgentProfile(
                    id=key,
                    name=legacy.name,
                    provider=legacy.provider,
                    model=legacy.model if legacy.provider else "",
                    voice=legacy.voice if legacy.provider else "",
                    call_instructions=legacy.instructions,
                )
            )
            if legacy.name == selected:
                default = key
        return AgentLibrary(profiles=tuple(profiles)), default
    except (TypeError, ValueError):
        raise ValueError(LIBRARY_ERROR) from None


def migrate_phone_profiles(qs: QSettings) -> None:
    """Persist the assignment before the library, which marks migration complete."""
    if qs.value("room/agent_profiles", "") != "" or not any(
        qs.contains(f"room/{k}") for k in _LEGACY
    ):
        return
    old = {k: qs.value(f"room/{k}") for k in _LEGACY if qs.contains(f"room/{k}")}
    library, default = _import_legacy(old)
    if not qs.contains("room/phone_profile_id"):
        qs.setValue("room/phone_profile_id", default)
    qs.setValue("room/agent_profiles", library.model_dump_json())
    qs.sync()
    if qs.status() == QSettings.Status.NoError:
        for key in _LEGACY:
            qs.remove(f"room/{key}")
        qs.sync()


def _read(settings: dict) -> tuple[AgentLibrary, str]:
    if not settings.get("agent_profiles") and any(k in settings for k in _LEGACY):
        return _import_legacy(settings)
    return AgentLibrary.read(settings.get("agent_profiles", "")), settings.get(
        "phone_profile_id", CONVERSATION
    )


def _phone(profile: AgentProfile) -> PhoneProfile:
    return PhoneProfile(
        name="" if profile.id == CONVERSATION else profile.name,
        provider=profile.provider,
        model=profile.model,
        voice=profile.voice,
        instructions=profile.call_instructions,
    )


def load_profiles(settings: dict) -> dict[str, PhoneProfile]:
    library, _ = _read(settings)
    return {p.id: _phone(p) for p in library.profiles}


def selected_profile(settings: dict) -> PhoneProfile:
    library, selected = _read(settings)
    profile = library.by_id().get(selected) if isinstance(selected, str) else None
    if profile is None:
        raise ValueError("Choose a valid agent in Communications → Calls.")
    if len(profile.call_instructions.strip()) > PHONE_INSTRUCTION_LIMIT:
        raise ValueError("Shorten the outgoing call instructions in Agent profiles.")
    return _phone(profile)
