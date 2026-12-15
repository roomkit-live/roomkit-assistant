"""Web searches populate a single card without a model display call."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from roomkit.tools.context import ToolCallContext, tool_turn_context

from roomkit_assistant.cards.search.results import SearchResults
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.widgets.main_window import MainWindow


def hit(i):
    return {"url": f"https://www.example.org/{i}", "title": f"Place {i}", "content": "Details"}


def reply(*indices):
    payload = {"kind": "results", "results": [hit(i) for i in indices]}
    return {"text": "Search response", "data": {"provider": "exa", "payload": payload}}


def test_sources_are_bounded_plain_text_and_invalid_or_duplicate_hits_are_ignored():
    results = SearchResults()
    for payload in [None, {}, {"kind": "not_performed"}, {"kind": "results", "results": []}]:
        assert results.add({"payload": payload}) is None
    hits = [
        None,
        {"url": "https://[bad"},
        {"url": "file:///tmp/hidden"},
        {"url": "https://user:password@example.org/"},
        {**hit(1), "content": "  Two\n lines    " + "a" * 300, "title": "x" * 150},
        {**hit(1), "url": hit(1)["url"] + "#fragment"},
        {"url": hit(2)["url"], "title": None},
    ]
    card = results.add({"payload": {"kind": "results", "results": hits}})
    assert len(card.items) == 2 and not card.continuation
    first, second = card.items
    assert first.value == "example.org" and len(first.label) == 96
    assert first.detail.startswith("Two lines ") and len(first.detail) == 240
    assert second.label == "example.org" and not second.value
    assert results.add(reply(1, 2)["data"]) is None
    more = results.add(reply(*range(1, 25))["data"])
    assert more.continuation and len(more.items) == 18
    assert more.items[:2] == card.items and results.add(reply(27)["data"]) is None


async def test_search_updates_one_card_and_respects_navigation_and_dismissal(qtbot, monkeypatch):
    search = pytest.importorskip("roomkit_tools.search")
    calls = AsyncMock(side_effect=[reply(1, 2, 3, 4), reply(4, 5), reply(6), reply(7)])
    monkeypatch.setattr(search.WebSearchTool, "call", calls)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window._header.assistant.click()
    engine = window._engine
    deck = window.assistant_mode.home.carousel

    async def ask():
        output = await engine._handle_tool_call("web_search", {"query": "Things to do"})
        assert output == "Search response"

    try:
        tools = await engine._setup_tools({})
        definition = next(t for t in tools.builtin if t["name"] == "web_search")
        assert "automatically" in definition["description"]
        engine._set_state(EngineState.ACTIVE)
        await ask()
        view = deck.cards["card:search"]
        assert view.current and view.pages() == 2 and not view.grab().isNull()
        view.forward.click()
        view.rows[0].click()
        assert view.expanded == 3
        await ask()
        assert view.page == 1 and view.expanded == 3
        assert len(view.data.items) == 5 and view.data.items[-1].label == "Place 5"
        view.dismiss.click()
        await ask()
        assert "card:search" not in deck.cards
        result = await engine._handle_tool_call(
            "show_card", {"type": "search", "action": "reopen"}
        )
        assert json.loads(result)["visible"] and len(view.data.items) == 6
        assert list(deck.cards) == ["card:search"]
        await engine._handle_tool_call(
            "show_card", {"type": "answer", "data": {"title": "Conversion", "value": "10 m"}}
        )
        assert not view.current
        engine.user_speaking.emit(True)
        await ask()
        assert deck.cards["card:search"] is view and view.current
        assert view.page == 0 and view.expanded is None
        assert [item.label for item in view.data.items] == ["Place 7"]
        assert calls.await_count == 4
        picks = {"title": "Top picks", "items": [{"label": "Park"}, {"label": "Museum"}]}
        await engine._handle_tool_call("show_card", {"type": "search", "data": picks})
        assert deck.cards["card:search"] is view
        assert [item.label for item in view.data.items] == ["Park", "Museum"]
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


async def test_concurrent_queries_share_sources_but_page_reads_add_nothing(qtbot, monkeypatch):
    search = pytest.importorskip("roomkit_tools.search")
    web = pytest.importorskip("roomkit_tools.web")

    async def lookup(self, args):
        await asyncio.sleep(0)
        return reply(0, args["query"])

    monkeypatch.setattr(search.WebSearchTool, "call", lookup)
    monkeypatch.setattr(web.WebFetchTool, "call", AsyncMock(return_value=reply("page")))
    engine = Engine()
    cards = []
    engine.card_requested.connect(cards.append)
    try:
        await engine._setup_tools({})
        engine._set_state(EngineState.ACTIVE)
        await asyncio.gather(
            *(engine._handle_tool_call("web_search", {"query": str(i)}) for i in range(1, 13)),
            *(engine._handle_tool_call("web_fetch", {"url": hit(i)["url"]}) for i in range(8)),
        )
        assert len(cards) == 12 and sum(not c.continuation for c in cards) == 1
        assert len(cards[-1].items) == 13
        assert {item.label for item in cards[-1].items} == {f"Place {i}" for i in range(13)}
    finally:
        await engine._cleanup()


async def test_openai_preserves_structured_answer_and_only_displays_sources(qtbot, monkeypatch):
    search = pytest.importorskip("roomkit_tools.search")
    payload = {"kind": "answer", "answer": "Full answer", "sources": [hit(1)]}
    data = {"provider": "openai", "payload": payload}
    call = AsyncMock(return_value={"text": "Model reply", "data": data})
    monkeypatch.setattr(search.WebSearchTool, "call", call)
    engine = Engine()
    cards = []
    engine.card_requested.connect(cards.append)
    try:
        await engine._setup_tools(
            {"web_search_provider": "openai", "openai_api_key": "test", "vc_openai_model": "model"}
        )
        engine._set_state(EngineState.ACTIVE)
        context = ToolCallContext()
        with tool_turn_context(call=context):
            output = await engine._handle_tool_call("web_search", {"query": "City"})
        assert context.structured_content == {"data": data}
        assert output == "Model reply" and call.await_count == 1
        assert len(cards) == 1 and cards[0].items[0].detail == "Details"
    finally:
        await engine._cleanup()


@pytest.mark.parametrize(
    "case", ["disabled", "joined", "event", "other_room", "new_turn", "final"]
)
async def test_only_current_private_results_can_update_the_card(qtbot, monkeypatch, case):
    search = pytest.importorskip("roomkit_tools.search")
    started = asyncio.Event()
    finish = asyncio.Event()

    async def lookup(self, args):
        started.set()
        await finish.wait()
        return reply(1)

    monkeypatch.setattr(search.WebSearchTool, "call", lookup)
    engine = Engine()
    cards = []
    engine.card_requested.connect(cards.append)
    try:
        engine._event_started = case == "event"
        engine._call_apps = ["meeting"] if case == "joined" else []
        settings = {"disabled_tools": '["show_card"]'} if case == "disabled" else {}
        await engine._setup_tools(settings)
        engine._set_state(EngineState.ACTIVE)
        with tool_turn_context(room_id="other" if case == "other_room" else None):
            pending = asyncio.create_task(
                engine._handle_tool_call("web_search", {"query": "City"})
            )
        await asyncio.wait_for(started.wait(), 2)
        if case == "new_turn":
            engine._set_state(EngineState.READY)
            engine._set_state(EngineState.ACTIVE)
        if case == "final":
            data = {"title": "Top picks", "items": [{"label": "The park"}]}
            await engine._handle_tool_call("show_card", {"type": "search", "data": data})
        finish.set()
        assert await pending == "Search response"
        assert [c.title for c in cards] == (["Top picks"] if case == "final" else [])
    finally:
        finish.set()
        await engine._cleanup()
