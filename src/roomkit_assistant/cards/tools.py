"""One compact show_card declaration, independent of the Qt views.

Voice providers with limited schema support can drop all but the first union
member. Advertise the combined vocabulary and validate the selected type locally.
"""

from __future__ import annotations

import json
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
from roomkit_assistant.cards.schema import Snapshot
from roomkit_assistant.cards.search.model import Search
from roomkit_assistant.cards.weather.model import Weather
from roomkit_assistant.cards.world_clock.model import WorldClock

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


SHOW_CARD_TOOL = {
    "type": "function",
    "name": "show_card",
    "description": (
        "Show a full-screen Assistant card automatically for these requests. Refresh follow-ups "
        "by sending the complete updated data for the same type. Use the user's language. "
        "Display only: first use the appropriate tool for actions or live facts. Use confirmed "
        "results or user-provided details only. Send only fields for the selected type. "
        "Omit unknown fields. Include source if known. If display fails, do not retry "
        "show_card. Answer directly using the confirmed information. "
        "Never show private excerpts, photos or credentials. For music controls, now playing "
        "or after starting music with any service, use music with title, artist and any "
        "confirmed player metadata, or empty data to request the local player. Timers, tasks "
        "and generated images have automatic cards."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "type": {"type": "string", "enum": ["music", *MODELS]},
            "id": {"type": "string", "enum": [music.MusicCard.id, *MODELS]},
            "data": {
                "type": "object",
                "description": "\n".join(f"{m.kind}: {m.usage}" for m in _MODELS),
                "properties": _FIELDS,
            },
        },
        "required": ["type"],
    },
}


def parse_card(arguments: dict[str, Any]) -> Snapshot | music.MusicCard:
    if not isinstance(arguments, dict) or arguments.keys() - {"type", "id", "data"}:
        raise ValueError("Expected type and data")
    kind = arguments.get("type")
    if kind == "music":
        return music.parse_card(arguments)
    if not isinstance(kind, str) or kind not in MODELS:
        raise ValueError("Unknown card type")
    if arguments.get("id", kind) != kind:
        raise ValueError("Omit id or match the card type")
    model = MODELS[kind]
    data = arguments.get("data")
    if isinstance(data, dict):
        # GPT-Live sometimes fills fields from sibling cards (e.g. title on
        # weather). Drop only those advertised siblings. Keep unknown keys so
        # the selected model still rejects unrecognised input, including actions.
        data = {
            key: value
            for key, value in data.items()
            if key in model.model_fields or key not in _FIELDS
        }
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        issue = exc.errors(include_input=False, include_context=False)[0]
        field = ".".join(str(part) for part in issue["loc"])
        raise ValueError(f"Invalid {kind} data {field[:80]}: {issue['msg']}") from None


def skipped_card(error: str = "") -> str:
    """A failed preview must not make the model restart a successful lookup."""
    return json.dumps(
        {
            "display": "skipped",
            "retryable": False,
            "instruction": "Do not retry show_card. Answer directly with the verified facts.",
            **({"error": error} if error else {}),
        }
    )
