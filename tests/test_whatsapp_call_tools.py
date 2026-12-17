"""In-call search, private texts and teardown with a simulated WhatsApp peer."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
import test_whatsapp_calls
from roomkit.core.exceptions import ToolRefusedError
from roomkit.models import ProviderResult
from test_whatsapp_access import LID, OTHER, OWNER
from test_whatsapp_chat import until

from roomkit_assistant.settings import save_settings
from roomkit_assistant.whatsapp_access import OwnerChat
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.whatsapp_call_tools import CallTools

setup = test_whatsapp_calls.setup
live = test_whatsapp_calls.live
TEXT = "Le Saint-Amour, Québec"
URL = "https://example.org/restaurant"


@pytest.mark.parametrize(("caller", "slot"), [(LID, Slot.PRIMARY), (OWNER, Slot.SECOND)])
async def test_search_and_text_on_the_same_live_line(live, monkeypatch, caller, slot):
    live.configure(slot, incoming_calls=True, web_search=True, remember=True)
    save_settings({"provider": "openai_live", "web_search_provider": "exa"})
    hits = [{"url": "file:///bad"}, {"url": URL}, {"url": URL}]
    lookup = AsyncMock(
        return_value={
            "text": "Restaurant in Québec",
            "data": {"provider": "exa", "payload": {"kind": "results", "results": hits}},
        }
    )
    monkeypatch.setattr("roomkit_tools.search.WebSearchTool.call", lookup)
    live.service.start()
    live.offers.append((1, caller))
    await until(lambda: live.provider.injected_texts)
    service = live.service.for_slot(slot)
    provider = live.provider
    session = next(iter(provider._sessions.values()))
    policy = live.voice.call_args.kwargs["live_policy"].render()
    assert "web_search" in policy and "send_whatsapp_text" in policy
    assert "restaurant" in live.voice.call_args.kwargs["backend_instructions"]
    assert "send_message" not in policy and "web_fetch" not in policy
    await provider.simulate_transcription(session, "Un restaurant à Québec ?", "user")
    await provider.simulate_tool_call(
        session, "find", "web_search", {"query": "restaurants Québec"}
    )
    await until(lambda: provider.tool_results)
    lookup.assert_awaited_once_with({"query": "restaurants Québec"})
    found = provider.tool_results[-1][2]
    assert URL in found and "file:///" not in found
    live.bot.source.send_text.assert_not_awaited()
    args = {"text": TEXT, "source": 1}
    await provider.simulate_tool_call(session, "write", "send_whatsapp_text", args)
    await until(lambda: len(provider.tool_results) == 2)
    assert "accepted" in provider.tool_results[-1][2]
    await provider.simulate_tool_call(session, "repeat", "send_whatsapp_text", args)
    await until(lambda: len(provider.tool_results) == 3)
    live.bot.source.send_text.assert_awaited_once_with(caller, TEXT + "\n" + URL)
    live.bot.send_text.assert_not_awaited()
    assert service.on_call
    await provider.simulate_audio(session, test_whatsapp_calls.PCM * 2)
    await until(lambda: live.peer.received)
    await provider.simulate_transcription(session, "Je t’ai envoyé les détails.")
    service.hangup()
    await until(lambda: service._session.call is None)
    reply = service._session.history[-1].content
    assert TEXT in reply and URL in reply and "Restaurant in Québec" not in reply
    assert "Je t’ai envoyé" in reply


def actions(send, *, active=lambda: True, **options):
    chat = OwnerChat(grant="a" * 64, incoming_calls=True, **options)
    return CallTools({}, chat, active, send, Mock())


async def test_text_cannot_change_destination_or_run_outside_the_call():
    send = AsyncMock()
    alive = True
    tools = actions(send, active=lambda: alive)
    for args in [{"text": TEXT, "to": OTHER}, {"text": " "}, {"text": TEXT, "source": 1}]:
        with pytest.raises(ToolRefusedError):
            await tools.serve("send_whatsapp_text", args)
    with pytest.raises(ToolRefusedError):
        await tools.serve("web_search", {"query": "restaurants"})
    alive = False
    with pytest.raises(ToolRefusedError):
        await tools.serve("send_whatsapp_text", {"text": TEXT})
    off = actions(send, call_text="off")
    assert not off.tools
    with pytest.raises(ToolRefusedError):
        await off.serve("send_whatsapp_text", {"text": TEXT})
    assert "explicitly asks" in actions(send, call_text="requested").instructions
    send.assert_not_awaited()


@pytest.mark.parametrize("failure", ["missing_ack", "exception", "cancelled"])
async def test_uncertain_send_is_never_retried(failure):
    send = AsyncMock(return_value=ProviderResult(success=True))
    if failure == "exception":
        send.side_effect = RuntimeError(OWNER)
    elif failure == "cancelled":
        send.side_effect = asyncio.CancelledError()
    tools = actions(send)
    if failure == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await tools.serve("send_whatsapp_text", {"text": TEXT})
    else:
        result = await tools.serve("send_whatsapp_text", {"text": TEXT})
        assert "unconfirmed" in result and OWNER not in result
    assert "unconfirmed" in await tools.serve("send_whatsapp_text", {"text": TEXT})
    send.assert_awaited_once_with(TEXT)
    tools._remember.assert_not_called()


async def test_hangup_during_lookup_discards_the_result(monkeypatch):
    started = asyncio.Event()
    finish = asyncio.Event()
    active = True

    async def search(_):
        started.set()
        await finish.wait()
        return "Do not forward this", {"payload": {"kind": "answer", "sources": [{"url": URL}]}}

    web = Mock(search_with_sources=search)
    monkeypatch.setattr("roomkit_assistant.whatsapp_search.configured", lambda _: web)
    send = AsyncMock()
    tools = actions(send, active=lambda: active, web_search=True)
    lookup = asyncio.create_task(tools.serve("web_search", {"query": "restaurants Québec"}))
    await asyncio.wait_for(started.wait(), timeout=2)
    active = False
    finish.set()
    with pytest.raises(ToolRefusedError):
        await lookup
    with pytest.raises(ToolRefusedError):
        await tools.serve("send_whatsapp_text", {"text": TEXT})
    send.assert_not_awaited()


async def test_search_opt_out_during_call_does_not_disable_text(monkeypatch):
    web = Mock(search_with_sources=AsyncMock())
    monkeypatch.setattr("roomkit_assistant.whatsapp_search.configured", lambda _: web)
    send = AsyncMock(return_value=ProviderResult(success=True, provider_message_id="out"))
    tools = actions(send, web_search=True)
    save_settings({"disabled_tools": '["web_search"]'})
    result = await tools.serve("web_search", {"query": "restaurants"})
    assert "unavailable" in result
    web.search_with_sources.assert_not_awaited()
    assert "accepted" in await tools.serve("send_whatsapp_text", {"text": TEXT})
    send.assert_awaited_once_with(TEXT)
