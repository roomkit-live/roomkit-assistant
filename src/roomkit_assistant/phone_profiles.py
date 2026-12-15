"""Phone profiles contain voice preferences only. The owner selects one in Settings."""

from __future__ import annotations

import json
from dataclasses import dataclass

from roomkit_assistant.settings import PHONE_INSTRUCTION_LIMIT

# Only these two preferences can override a provider's Conversation configuration.
VOICE_KEYS = {
    "openai_live": ("openai_live_model", "openai_live_voice"),
    "openai": ("openai_model", "openai_voice"),
    "gemini": ("model", "voice"),
    "xai": ("xai_model", "xai_voice"),
}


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


def valid_name(name: str) -> bool:
    return (
        bool(name.strip())
        and len(name) <= 60
        and name.isprintable()
        and name.casefold() != "conversation"
    )


def load_profiles(settings: dict) -> dict[str, PhoneProfile]:
    profiles = {"": PhoneProfile(instructions=settings.get("phone_instructions", ""))}
    try:
        rows = json.loads(settings.get("phone_profiles", "[]"))
    except (ValueError, TypeError):
        return profiles
    if not isinstance(rows, list):
        return profiles
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            profile = PhoneProfile(**row)
        except TypeError:
            continue
        if not all(isinstance(value, str) for value in vars(profile).values()):
            continue
        if not valid_name(profile.name) or profile.name in profiles:
            continue
        if profile.provider and (
            profile.provider not in VOICE_KEYS
            or not all(
                s and s.isprintable() and len(s) <= 256 for s in (profile.model, profile.voice)
            )
        ):
            continue
        profiles[profile.name] = profile
    return profiles


def selected_profile(settings: dict) -> PhoneProfile:
    profile = load_profiles(settings).get(settings.get("phone_profile", ""))
    if profile is None:
        raise ValueError("Select a valid phone agent profile in Communications → Calls.")
    if len(profile.instructions.strip()) > PHONE_INSTRUCTION_LIMIT:
        raise ValueError("Shorten the phone agent instructions in Communications → Calls.")
    return profile
