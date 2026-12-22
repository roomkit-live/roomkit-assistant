"""Starting points for new profiles and independent, named lists of tool IDs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from roomkit_assistant.account_config import upgrade_grants

SETTING = "agent_tool_sets"

QUICK_ADD = {
    "Web research": ("web_search", "web_fetch"),
    "Read documents": ("list", "read", "pdf_read"),
    "Timers": ("timer_start", "timer_list", "timer_pause", "timer_resume", "timer_cancel"),
    "Agenda": ("get_agenda", "get_reminders"),
}

BUILTIN_SETS = {
    **QUICK_ADD,
    "Personal planning": (
        "get_current_date",
        "get_current_time",
        "convert_time",
        *QUICK_ADD["Agenda"],
    ),
    "Everyday essentials": ("get_weather", "get_route", "get_current_date", "get_current_time"),
    "Phone calls": ("telephony_call", "telephony_get_call_status", "telephony_hangup"),
    "Smart home": ("get_home_status", "control_home_device"),
    "Development": (*QUICK_ADD["Read documents"], "task_progress", "start_conversation_task"),
    "Monitoring": (
        *QUICK_ADD["Web research"],
        "manage_watches",
        "manage_automations",
        "list_notifications",
    ),
}


@dataclass(frozen=True)
class ProfileTemplate:
    name: str
    personality: str = ""
    instructions: str = ""
    tools: tuple[str, ...] = ()
    call_instructions: str = ""
    whatsapp_instructions: str = ""


TEMPLATES = (
    ProfileTemplate("Blank"),
    ProfileTemplate(
        "Personal assistant",
        "Concise",
        "Help me plan my day. Flag scheduling conflicts and suggest a realistic next step.",
        (*BUILTIN_SETS["Personal planning"], "get_weather", "manage_checklist", "web_search"),
    ),
    ProfileTemplate(
        "Family assistant",
        "Casual",
        "Help organize family activities, shopping lists and meals. Ask about dietary needs.",
        ("manage_checklist", "manage_recipe", "get_weather", *QUICK_ADD["Timers"]),
        whatsapp_instructions="Help plan family activities and meals. Respect everyone's privacy.",
    ),
    ProfileTemplate(
        "Research assistant",
        "Professional",
        "Compare sources, cite links or document pages, and explain any gaps in the evidence.",
        (*QUICK_ADD["Web research"], *QUICK_ADD["Read documents"]),
    ),
    ProfileTemplate(
        "Receptionist",
        "Professional",
        "Help me prepare calls and summarize requests, contact details and next steps.",
        BUILTIN_SETS["Phone calls"],
        call_instructions=(
            "Introduce yourself as an AI assistant. Explain the reason for the call, "
            "confirm names and take a message if needed."
        ),
    ),
    ProfileTemplate(
        "Developer",
        "Technical",
        "Explain the proposed change, work within the selected project and verify the result.",
        BUILTIN_SETS["Development"],
    ),
    ProfileTemplate(
        "WhatsApp assistant",
        "Casual",
        "Keep replies short and put useful details such as addresses and links in writing.",
        ("web_search",),
        whatsapp_instructions=(
            "Answer in the sender's language. Keep replies friendly and brief. "
            "Use only information shared in this chat."
        ),
    ),
)


class ToolSets(BaseModel):
    """Snapshots only. Updating this library can never change a profile's grants."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    version: Literal[1] = 1
    sets: dict[str, tuple[str, ...]] = {}

    @field_validator("sets")
    @classmethod
    def _legacy_grants(cls, sets: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
        return {name: upgrade_grants(keys) for name, keys in sets.items()}

    @model_validator(mode="after")
    def _validate(self) -> Self:
        names: set[str] = set()
        for name, keys in self.sets.items():
            if not self.valid_name(name) or name.casefold() in names:
                raise ValueError("Invalid tool set name")
            names.add(name.casefold())
            if not keys or len(set(keys)) != len(keys) or any(not k.strip() for k in keys):
                raise ValueError("Invalid tool set entries")
        return self

    @staticmethod
    def valid_name(name: str) -> bool:
        return bool(name and name == name.strip() and name.isprintable() and len(name) <= 60)

    @classmethod
    def read(cls, raw: object) -> Self:
        if raw == "":
            return cls()
        if not isinstance(raw, str):
            raise ValueError("Invalid tool set library")
        value = cls.model_validate_json(raw)
        if value.model_fields_set != {"version", "sets"}:
            raise ValueError("Incomplete tool set library")
        return value
