"""Every declared type has a view and a strict, bounded input model."""

import json

import pytest

from roomkit_assistant.cards.capture.model import Capture
from roomkit_assistant.cards.gallery.model import Gallery
from roomkit_assistant.cards.snapshots import VIEWS
from roomkit_assistant.cards.tools import MODELS, SHOW_CARD_TOOL, parse_card


def test_calculations_and_confirmations_request_a_card_before_answering():
    from roomkit_assistant.session_prompt import base_prompt

    def prompt(names, personal=True):
        return base_prompt({}, names, voice_note="", personal=personal)

    instructions = prompt({"show_card"})
    assert "show_card" in instructions and "percentages" in instructions
    assert "before giving or confirming" in instructions
    assert "show_card" not in prompt(set())
    assert "show_card" not in prompt({"show_card"}, personal=False)


async def test_card_guidance_reaches_gemini_voice_channel_and_live_delegation():
    from roomkit.providers.gemini.realtime_config import build_live_config

    from roomkit_assistant.live_backend import describe_tools
    from roomkit_assistant.toolset import ToolSet

    toolset = ToolSet(builtin=[SHOW_CARD_TOOL], cli=[], mcp=[])
    gemini = build_live_config("gemini-4-live", tools=toolset.all)
    voice = await toolset.turn_config()(None, None)
    (card,) = gemini.tools[0].function_declarations
    assert card.description == voice.tools[0].description == SHOW_CARD_TOOL["description"]
    for text in (card.description, " ".join(describe_tools(toolset))):
        assert "percentages" in text
        assert "playback" in text
    assert "percentages" not in " ".join(describe_tools(ToolSet(builtin=[], cli=[], mcp=[])))


def test_one_portable_declaration_covers_only_model_driven_cards():
    params = SHOW_CARD_TOOL["parameters"]["properties"]
    assert set(params["type"]["enum"]) == {"music", *MODELS}
    assert set(VIEWS) == {"follow_up", "skill_task", Gallery.id, Capture.id, *MODELS}
    fields = params["data"]["properties"]
    for model in MODELS.values():
        assert model.model_fields.keys() <= fields.keys()
        assert model.usage in params["data"]["description"]
    assert fields["items"]["items"]["required"] == ["label"]
    assert fields["daily"]["items"]["required"] == ["label", "temperature"]
    for unsupported in ("$ref", "$defs", "anyOf", "oneOf", "additionalProperties"):
        assert unsupported not in json.dumps(params)


@pytest.mark.parametrize(
    "arguments",
    [
        {"type": "timer", "data": {"seconds": 10}},
        {"type": "capture", "data": {"url": "https://example.org/image"}},
        {"type": "gallery", "data": {"url": "https://example.org/image"}},
        {"type": "task", "data": {}},
        {"type": "weather", "id": "now_playing"},
        {"type": "answer", "id": "task", "data": {"title": "A", "value": "B"}},
        {"type": "answer", "data": {"title": " ", "value": "B"}},
        {"type": "answer", "data": {"title": "A", "value": "B", "command": "open"}},
        {"type": "recipe", "data": {"title": "A", "steps": []}},
        {"type": "recipe", "data": {"title": "A", "steps": ["a" * 241]}},
        {"type": "search", "data": {"title": "A", "items": [{"label": "A", "url": "file:///a"}]}},
        {"type": "home", "data": {"title": "A", "items": [{"label": "Lamp"}]}},
        {"type": "home", "data": {"title": "A", "items": [{"label": "Lamp", "value": " "}]}},
        {"type": "home", "data": {"title": "A", "items": []}},
        {"type": "checklist", "data": {"title": " ", "items": [{"label": "Milk"}]}},
        {"type": "checklist", "data": {"title": "A", "items": [{"label": " "}]}},
        {"type": "checklist", "data": {"title": "A", "items": [{"label": "Milk", "value": 0}]}},
        {"type": "checklist", "data": {"title": "A", "items": [{"label": "A"}] * 19}},
        {"type": "answer", "data": {"title": "A", "value": "B", "source": "x" * 97}},
        {"type": "answer", "data": {"title": "A", "value": "B", "detail": "x" * 241}},
        {"type": "answer", "data": {"title": "A", "value": ""}},
        {"type": "world_clock", "data": {"location": "A", "timezone": "../secret"}},
        {"type": "world_clock", "data": {"location": "A", "timezone": "Invalid/Zone"}},
        {"type": "agenda", "data": {"title": "A", "items": [{"label": 7}]}},
        {"type": ["home"]},
        {"type": "agenda", "data": None},
    ],
)
def test_invalid_card_data_is_rejected(arguments):
    with pytest.raises(ValueError):
        parse_card(arguments)


@pytest.mark.parametrize("empty", ["", " \n ", None])
@pytest.mark.parametrize(
    ("kind", "data"),
    [
        ("checklist", {"title": "Shopping", "items": [{"label": "Milk"}]}),
        ("answer", {"title": "Conversion", "value": "180 °C"}),
        ("route", {"origin": "A", "destination": "B", "value": "10 min"}),
    ],
)
def test_empty_optional_text_matches_an_omitted_field(kind, data, empty):
    expected = parse_card({"type": kind, "data": data})
    filled = {**data, "source": empty}
    if kind == "checklist":
        filled["items"] = [{"label": "Milk", "value": empty, "detail": empty}]
    else:
        filled["detail"] = empty
    assert parse_card({"type": kind, "data": filled}) == expected


@pytest.mark.parametrize(
    "invalid",
    [
        {"unit": "K"},
        {"temperature": float("nan")},
        {"temperature": True},
        {"temperature": "21"},
        {"icon": "javascript"},
        {"feels_like": float("inf")},
        {"daily": [{"temperature": 0}]},
        {"hourly": [{"label": "Now", "temperature": 0}] * 25},
    ],
)
def test_weather_records_are_validated_recursively(invalid):
    data = dict(location="Paris", period="Today", condition="Fine", temperature=15, unit="C")
    with pytest.raises(ValueError):
        parse_card({"type": "weather", "data": {**data, **invalid}})


def test_shared_schema_does_not_relax_weather_validation():
    data = dict(
        title="Weather", location="Paris", period="Now", condition="Fine", temperature=15, unit="C"
    )
    card = parse_card({"type": "weather", "data": data})
    assert card.location == "Paris" and not hasattr(card, "title")
    assert data["title"] == "Weather"
    for invalid in ({"location": None}, {"temperature": "15"}, {"command": "open"}):
        with pytest.raises(ValueError):
            parse_card({"type": "weather", "data": {**data, **invalid}})


def test_a_sibling_property_cannot_replace_a_required_field():
    with pytest.raises(ValueError, match="location"):
        parse_card(
            {
                "type": "weather",
                "data": dict(
                    title="Paris", period="Today", condition="Fine", temperature=15, unit="C"
                ),
            }
        )
