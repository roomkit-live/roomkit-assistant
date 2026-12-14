"""Every declared type has a view and a strict, bounded input model."""

import json

import pytest

from roomkit_assistant.cards.gallery.model import Gallery
from roomkit_assistant.cards.snapshots import VIEWS
from roomkit_assistant.cards.tools import MODELS, SHOW_CARD_TOOL, parse_card


def test_one_portable_declaration_covers_only_model_driven_cards():
    params = SHOW_CARD_TOOL["parameters"]["properties"]
    assert set(params["type"]["enum"]) == {"music", *MODELS}
    assert set(VIEWS) == {Gallery.id, *MODELS}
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
        {"type": "home", "data": {"title": "A", "items": []}},
        {"type": "checklist", "data": {"title": "A", "items": [{"label": "A"}] * 19}},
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
