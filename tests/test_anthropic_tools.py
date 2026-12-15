"""Check the tool definitions RoomKit sends to the Anthropic SDK."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from jsonschema import Draft202012Validator
from roomkit.providers.ai import AIContext, AIMessage, AITool

from roomkit_assistant.phone_tools import PhoneLine, PhoneTools
from roomkit_assistant.providers import create_ai_provider
from roomkit_assistant.toolset import ToolSet


async def sent_tools(monkeypatch, tools):
    client = MagicMock()
    client.close = AsyncMock()
    stream = client.messages.stream.return_value.__aenter__.return_value
    delta = SimpleNamespace(type="text_delta", text="Bonjour !")
    stream.__aiter__.return_value = [SimpleNamespace(type="content_block_delta", delta=delta)]
    stream.get_final_message = AsyncMock(
        return_value=SimpleNamespace(
            content=[],
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=1, output_tokens=2),
        )
    )
    monkeypatch.setattr("anthropic.AsyncAnthropic", Mock(return_value=client))
    provider = create_ai_provider("anthropic", {"anthropic_api_key": "test-only"})
    context = AIContext(messages=[AIMessage(role="user", content="Salut")], tools=tools)
    original = context.model_dump()
    try:
        assert (await provider.generate(context)).content == "Bonjour !"
    finally:
        await provider.close()
    assert context.model_dump() == original
    return client.messages.stream.call_args.kwargs["tools"]


async def test_greeting_with_phone_calls_enabled(monkeypatch):
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    line = PhoneLine("test", AsyncMock(), transfers=True)
    monkeypatch.setattr(PhoneTools, "_sip_line", lambda *_: line)
    settings = {
        "phone_enabled": True,
        "phone_host": "test.invalid",
        "phone_whatsapp_enabled": False,
    }
    phone = PhoneTools(SimpleNamespace(_room_id="test"), settings, frozenset())
    try:
        turn = await ToolSet(phone.definitions(), [], []).turn_config()(None, None)
        sent = await sent_tools(monkeypatch, turn.tools)
    finally:
        await phone.close()

    schemas = {t["name"]: t["input_schema"] for t in sent}
    assert list(schemas) == [t.name for t in turn.tools]
    for name, args in (
        ("telephony_call", {"goal": "Ask for hours", "service": "sip"}),
        ("telephony_blind_transfer", {"call_id": "test"}),
    ):
        schema = schemas[name]
        assert not {"oneOf", "anyOf", "allOf"}.intersection(schema)
        assert schema["type"] == "object"
        valid = Draft202012Validator(schema).is_valid
        assert valid({**args, "contact": "Reception"})
        assert valid({**args, "phone_number": "+12025550123"})
        assert not valid({"contact": "Reception"})
        assert not valid({**args, "phone_number": "invalid"})
        assert not valid(args)
        assert not valid({**args, "contact": "Reception", "phone_number": "+12025550123"})
        assert not valid({**args, "contact": "Reception", "unknown": True})


async def test_deferred_tool_keeps_nested_choices_and_existing_conditions(monkeypatch):
    schema = {
        "type": "object",
        "properties": {"id": {"anyOf": [{"type": "string"}, {"type": "integer"}]}},
        "oneOf": [{"required": ["id"]}, {"required": ["name"]}],
        "allOf": [{"required": ["region"]}],
        "if": {"required": ["name"]},
        "then": {"required": ["city"]},
    }
    plain = AITool(name="clock", description="Time")
    deferred = AITool(name="lookup", description="Find", parameters=schema, defer_loading=True)
    _, sent = await sent_tools(monkeypatch, [plain, deferred])

    assert sent["defer_loading"] is True
    result = sent["input_schema"]
    assert not {"oneOf", "anyOf", "allOf"}.intersection(result)
    assert result["properties"] == schema["properties"]
    valid = Draft202012Validator(result).is_valid
    assert valid({"id": 42, "region": "QC"})
    assert not valid({"id": 42})
    assert not valid({"name": "Park", "region": "QC"})
    assert valid({"name": "Park", "region": "QC", "city": "Sherbrooke"})
    assert not valid({"id": 42, "name": "Park", "region": "QC", "city": "Sherbrooke"})
