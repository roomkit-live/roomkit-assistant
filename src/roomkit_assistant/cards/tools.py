"""One compact show_card declaration, independent of the Qt views.

Voice providers with limited schema support can drop all but the first union
member. Advertise the combined vocabulary and validate the selected type locally.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from roomkit_assistant.cards.agenda.model import Agenda
from roomkit_assistant.cards.answer.model import Answer
from roomkit_assistant.cards.checklist.model import Checklist
from roomkit_assistant.cards.home.model import Home
from roomkit_assistant.cards.music import model as music
from roomkit_assistant.cards.recipe.model import Recipe
from roomkit_assistant.cards.reminders.model import Reminders
from roomkit_assistant.cards.route.model import Route
from roomkit_assistant.cards.schema import CorrectableCardError, Snapshot
from roomkit_assistant.cards.search.model import Search
from roomkit_assistant.cards.weather.model import Weather
from roomkit_assistant.cards.world_clock.model import WorldClock

logger = logging.getLogger(__name__)

_MODELS: tuple[type[Snapshot], ...] = (
    Weather,
    Agenda,
    Reminders,
    Home,
    Checklist,
    Recipe,
    Route,
    Search,
    Answer,
    WorldClock,
)
MODELS = {model.kind: model for model in _MODELS}


def _field(schema: dict, definitions: dict) -> dict:
    """Inline nested row schemas. Optional fields are omitted on the wire."""
    if "$ref" in schema:
        return _field(definitions[schema["$ref"].split("/")[-1]], definitions)
    if "anyOf" in schema:
        value, empty = schema["anyOf"]
        assert empty == {"type": "null"}
        return _field(value, definitions)
    local_only = {"title", "default", "minItems", "additionalProperties", "minLength", "maxLength"}
    result = {k: v for k, v in schema.items() if k not in local_only}
    if "items" in schema:
        result["items"] = _field(schema["items"], definitions)
    if "properties" in schema:
        result["properties"] = {
            name: _field(value, definitions) for name, value in schema["properties"].items()
        }
    return result


def _data_fields() -> dict:
    fields = dict(music.FIELDS)
    for model in _MODELS:
        schema = model.model_json_schema()
        for name, value in schema["properties"].items():
            fields[name] = _field(value, schema.get("$defs", {}))
    return fields


_FIELDS = _data_fields()
CONTROL_ACTIONS = ("status", "reopen")


ANSWER_GUIDANCE = (
    "For percentages, calculations and unit conversions, call show_card with type answer "
    "before giving or confirming the result, even if the user suggests an answer."
)
CARD_GUIDANCE = (
    f"{ANSWER_GUIDANCE} "
    "Show final web recommendations on a search card. "
    "The music card only displays a player. For playback requests use a playback tool first."
)

SHOW_CARD_TOOL: dict[str, Any] = {
    "type": "function",
    "name": "show_card",
    "description": (
        f"Show and manage Assistant cards. {CARD_GUIDANCE} "
        "For type answer, put the question in data.title and the result with units in data.value. "
        "For music, use confirmed player metadata or omit data to display the local player. "
        "If playback fails, report the error. Never repeat a playback command to fix a card. "
        "Use show with complete data for every change, reopen to redisplay, status to check "
        "visibility and page. Use the user's language. Use confirmed results or user-provided "
        "details only. Send only fields for the selected type. Include source if known. "
        "Follow retry instructions for this turn. Honor new explicit retry requests. "
        "Never show private excerpts, photos or credentials. Timers, tasks and generated images "
        "have automatic cards."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "type": {"type": "string", "enum": ["music", *MODELS]},
            "action": {
                "type": "string",
                "enum": ["show", *CONTROL_ACTIONS],
                "description": "Defaults to show. Use status or reopen without data.",
            },
            "id": {"type": "string", "enum": [music.MusicCard.id, *MODELS]},
            "data": {
                "type": "object",
                "description": f"music: {music.MusicCard.usage}\n"
                + "\n".join(f"{m.kind}: {m.usage}" for m in _MODELS),
                "properties": _FIELDS,
            },
        },
        "required": ["type"],
    },
}


def without_card(declaration: dict, kind: str) -> dict:
    """Reserve a slot for its dedicated tool without changing the shared declaration."""
    from copy import deepcopy

    tool = deepcopy(declaration)
    fields = tool["parameters"]["properties"]
    for key in ("type", "id"):
        fields[key]["enum"].remove(kind)
    fields["data"]["description"] = "\n".join(
        line
        for line in fields["data"]["description"].splitlines()
        if not line.startswith(f"{kind}:")
    )
    if kind == "recipe":
        fields["data"]["properties"].pop("steps", None)
    return tool


@dataclass(frozen=True)
class CardCommand:
    """An operation on a card in the current conversation."""

    kind: str
    action: str


def _selected_fields(data: Any, fields: Collection[str]) -> Any:
    # A voice provider can include fields from other cards in the shared schema.
    # Keep unknown fields so each validator still rejects unadvertised input.
    if not isinstance(data, dict):
        return data
    return {k: v for k, v in data.items() if k in fields or k not in _FIELDS}


def parse_card(arguments: dict[str, Any]) -> Snapshot | music.MusicCard | CardCommand:
    if (
        not isinstance(arguments, dict)
        or arguments.keys()
        - {
            "type",
            "id",
            "data",
            "action",
            "labels",
        }
        or arguments.get("labels") not in (None, [])
    ):
        raise ValueError("Expected type and data")
    kind = arguments.get("type")
    action = arguments.get("action", "show")
    data = arguments.get("data")
    if not isinstance(kind, str) or (kind != "music" and kind not in MODELS):
        raise ValueError("Unknown card type")
    slot = music.MusicCard.id if kind == "music" else kind
    if arguments.get("id", slot) != slot:
        raise ValueError("Omit id or match the card type")
    if action in CONTROL_ACTIONS:
        # Providers can repeat stale display fields. Only the existing local
        # view is authoritative for these commands, even when it is missing.
        return CardCommand(kind, action)
    if action != "show":
        raise ValueError("Invalid action for this card type")
    if kind == "music":
        return music.parse_card({"type": kind, "data": _selected_fields(data, music.FIELDS)})
    model = MODELS[kind]
    try:
        return model.model_validate(_selected_fields(data, model.model_fields))
    except ValidationError as exc:
        issue = exc.errors(include_input=False, include_context=False)[0]
        # Unknown keys and validation messages can contain private card data.
        root = next(iter(issue["loc"]), "")
        logger.info(
            "Rejected %s card (field=%s, reason=%s)",
            kind,
            root if root in model.model_fields else "data",
            issue["type"],
        )
        field = ".".join(str(part) for part in issue["loc"])
        raise ValueError(f"Invalid {kind} data {field[:80]}: {issue['msg']}") from None


def skipped_card(error: str | ValueError = "") -> str:
    """A failed preview must not make the model restart a successful lookup."""
    instruction = (
        error.instruction
        if isinstance(error, CorrectableCardError)
        else "Do not retry show_card during this turn. Report the failure. "
        "A new explicit user request allows another attempt."
    )
    return json.dumps(
        {
            "display": "skipped",
            "retryable": isinstance(error, CorrectableCardError),
            "instruction": instruction,
            **({"error": str(error)} if error else {}),
        }
    )
