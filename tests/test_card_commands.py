"""Follow-ups change the actual card in a private conversation."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from roomkit import RealtimeVoiceChannel, RoomKit
from roomkit.voice.realtime import MockRealtimeProvider, MockRealtimeTransport
from vc_harness import until

from roomkit_assistant.cards import snapshots
from roomkit_assistant.cards.checklist import live
from roomkit_assistant.cards.tools import parse_card
from roomkit_assistant.conversations import Conversation, ConversationStore
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.widgets.main_window import MainWindow

GROCERIES = {"title": "Shopping", "labels": ["Milk", "Coffee", "Eggs", "Chocolate"]}


@pytest.fixture
def window(qtbot):
    pytest.importorskip("roomkit_tools.checklist")
    widget = MainWindow()
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)
    widget._header.assistant.click()
    widget._engine._set_state(EngineState.ACTIVE)
    engine = widget._engine
    widget._history.current = Conversation(id=engine._room_id)
    engine._setup_checklist([], frozenset())
    yield widget
    widget._engine._set_state(EngineState.IDLE)
    widget.assistant_mode.snapshots.clear()


async def command(window, action, **data):
    args = {"action": action, **data}
    return json.loads(await window._engine._handle_tool_call("manage_checklist", args))


async def test_live_add_cookies_and_reopen_the_same_page(window):
    engine = window._engine
    provider = MockRealtimeProvider()
    deck = window.assistant_mode.home.carousel
    logged = []
    engine.tool_started.connect(lambda call: logged.append(call.arguments_json))
    engine.tool_finished.connect(lambda result: logged.append(result.text))
    try:
        session = await engine._start_session(
            RoomKit,
            RealtimeVoiceChannel,
            provider,
            MockRealtimeTransport(),
            "",
            "mock",
            24000,
            [engine._checklist.definition(cards=True)],
            engine._handle_tool_call,
            settings={"conversation_memory": False},
        )

        async def live(**kwargs):
            index = len(provider.tool_results)
            await provider.simulate_tool_call(session, str(index), "manage_checklist", kwargs)
            await until(lambda: len(provider.tool_results) > index)
            return json.loads(provider.tool_results[index][2])

        first = await live(action="create", **GROCERIES)
        assert first["display"] == "center" and first["visible"]
        view = deck.cards["card:checklist"]
        view.rows[1].click()
        await until(lambda: view.checked == {1})
        added = await live(action="add", title=GROCERIES["title"], labels=["Cookies"])
        assert added["changed"] == 1 and added["item_count"] == 5
        assert added["checked_count"] == 1 and added["page"] == added["pages"] == 2
        assert "Cookies" in view.rows[1].accessibleName()
        assert (await live(action="add", labels=["Cookies"]))["changed"] == 0
        view.dismiss.click()
        status = await live(action="status", title=GROCERIES["title"], labels=["Cookies"])
        assert status["display"] == "dismissed" and not status["visible"]
        assert status["items"] == [
            {"label": label, "checked": label == "Coffee"}
            for label in ("Milk", "Coffee", "Eggs", "Chocolate", "Cookies")
        ]
        assert "items" not in json.loads(logged[-1])
        assert json.loads(logged[-1])["checked_count"] == 1
        assert not deck.cards
        result = await live(action="show", title="", labels=[])
        assert result["display"] == "center" and result["page"] == 2
        assert result["item_count"] == 5 and result["items"] == status["items"]
        assert list(deck.cards) == ["card:checklist"]
        assert deck.cards["card:checklist"] is view and view.checked == {1}
        assert "Cookies" not in str(logged)
        assert "Coffee" not in str(logged)
        view.back.click()
        assert (await live(action="status"))["page"] == 1
    finally:
        await engine._cleanup()


@pytest.mark.parametrize(
    "event",
    ["none", "delegated", "next turn", "tap", "dismiss", "disabled", "new session", "unrelated"],
)
async def test_french_spoken_promise_only_prompts_while_still_pending(window, monkeypatch, event):
    engine = window._engine
    provider = MockRealtimeProvider()
    session = object()
    send = AsyncMock()
    monkeypatch.setattr(engine, "_session", session)
    monkeypatch.setattr(engine, "_channel", SimpleNamespace(inject_text=send))
    monkeypatch.setattr(live, "_GRACE_SECONDS", 0.05)
    live.ChecklistFollowUp(engine, provider)
    await command(window, "create", title="Courses", labels=["Farine"])
    view = window.assistant_mode.home.carousel.cards["card:checklist"]
    await provider.simulate_speech_start(session)
    await provider.simulate_transcription(session, "OK, et tu peux cocher la farine ?", "user")
    reply = "D’accord, je coche la farine." if event != "unrelated" else "Le pain est farineux."
    await provider.simulate_transcription(session, reply)
    if event == "delegated":
        await provider.simulate_delegation(session, "request", "hosted")
    elif event == "next turn":
        await provider.simulate_speech_start(session)
    elif event == "tap":
        view.rows[0].click()
    elif event == "dismiss":
        view.dismiss.click()
    elif event == "disabled":
        engine._disabled_tools = frozenset({"show_card"})
    elif event == "new session":
        engine._session = object()
    await until(
        lambda: not any(t.get_name() == "checklist_follow_up" for t in engine._owned_tasks)
    )
    assert send.await_count == (1 if event == "none" else 0)
    assert view.checked == ({0} if event == "tap" else set())


async def test_reopen_selects_a_side_card_but_respects_the_clock_and_compact_mode(window):
    await command(window, "create", **GROCERIES)
    home = window.assistant_mode.home
    await window._engine._handle_tool_call(
        "show_card", {"type": "answer", "data": {"title": "Time", "value": "12"}}
    )
    assert (await command(window, "status"))["display"] == "side"
    assert home.carousel.selected == "card:answer"
    assert (await command(window, "show"))["display"] == "center"
    home.clock.click()
    result = await command(window, "show")
    assert not result["visible"] and "clock" in result["hint"]
    assert not home.carousel.isVisible()
    home.clock.click()
    window.showNormal()
    result = await command(window, "status")
    assert not result["visible"] and "F11" in result["hint"]


async def test_french_grocery_follow_up_preserves_the_list_and_ticks(window):
    labels = ["Café", "Chocolat", "Yaourt", "Bière"]
    title = "Liste de courses"
    await command(window, "create", title=title, labels=labels)
    await command(window, "check", title="", labels=["Café"])
    added = await command(window, "add", title=title, labels=["Jus d’orange"])
    assert added["changed"] == 1 and added["page"] == 2
    assert added["title"] == title and added["checked_count"] == 1
    assert [item["label"] for item in added["items"]] == [*labels, "Jus d’orange"]
    assert window._history.current.checklist["items"] == added["items"]
    status = await command(window, "status", title="", labels=labels)
    assert status["items"] == added["items"] and status["changed"] == 0
    assert (await command(window, "uncheck", title=title, labels=["Café"]))["changed"] == 1
    assert (await command(window, "remove", title=title, labels=["Bière"]))["changed"] == 1


@pytest.mark.parametrize("action", ["status", "show"])
async def test_missing_list_does_not_prompt_a_status_loop(window, action):
    result = await command(window, action, title="", labels=[])
    assert "No checklist" in result["error"]
    assert result["retryable"] is False
    assert "check status" not in result["instruction"].lower()


async def test_unused_arguments_cannot_replace_or_redirect_the_list(window):
    before = await command(window, "create", **GROCERIES)
    for args in ({"labels": []}, {"labels": ["Tea"], "room_id": "another"}):
        assert "error" in await command(window, "add", title="Other", **args)
    assert "error" in await command(window, "create", title="", labels=["Tea"])
    assert "error" in await command(window, "status", room_id="another")
    after = await command(window, "show", title="Other", labels=["Tea"])
    assert after["title"] == before["title"] and after["items"] == before["items"]


async def test_edits_are_atomic_and_taps_are_serialized(window):
    await command(window, "create", **GROCERIES)
    view = window.assistant_mode.home.carousel.cards["card:checklist"]
    view.rows[0].click()
    view.rows[0].click()
    await until(
        lambda: not any(t.get_name() == "checklist_tap" for t in window._engine._owned_tasks)
    )
    assert not view.checked
    bad = await command(window, "check", labels=["Coffee", "Bread"])
    assert "error" in bad and not view.checked
    result = await command(window, "check", labels=["coffee", "Chocolate"])
    assert result["checked_count"] == 2 and result["page"] == 2
    assert (await command(window, "check", labels=["coffee"]))["changed"] == 0
    assert "error" in await command(window, "remove", labels=["Milk", "Bread"])
    assert (await command(window, "remove", labels=["Milk"]))["checked_count"] == 2
    await command(window, "uncheck", labels=["Chocolate"])
    assert view.checked == {0}
    assert (await command(window, "status"))["items"][0] == {"label": "Coffee", "checked": True}


async def test_expired_view_restores_from_history(window, monkeypatch):
    engine = window._engine
    history = window._history
    await command(window, "create", **GROCERIES)
    await command(window, "check", labels=["Eggs"])
    home = window.assistant_mode
    home.home.carousel.cards["card:checklist"].dismiss.click()
    monkeypatch.setattr(snapshots, "monotonic", lambda: 10**12)
    home.snapshots.expire()
    assert (await command(window, "status"))["display"] == "missing"
    assert not home.home.carousel.cards
    history.save()
    history.current = ConversationStore().get(engine._room_id)
    assert history.current.checklist["items"][2]["checked"]
    engine._setup_checklist([], frozenset())
    assert (await command(window, "show"))["checked_count"] == 1
    assert home.home.carousel.cards["card:checklist"].checked == {2}
    await history.store.delete(engine._room_id)
    assert ConversationStore().get(engine._room_id) is None


async def test_private_list_never_written_and_isolated_from_next_room(window):
    engine = window._engine
    window._history.current.persistent = False
    await command(window, "create", **GROCERIES)
    window._history.save()
    assert ConversationStore().get(engine._room_id) is None
    assert window._history.current.checklist["title"] == "Shopping"
    engine._room_id = "other"
    assert "error" in await command(window, "status")
    engine._setup_checklist([], frozenset())
    assert "error" in await command(window, "status")


async def test_disabled_cards_and_lists_are_independent(window):
    from roomkit.tools.context import tool_turn_context

    engine = window._engine
    engine._disabled_tools = frozenset({"show_card"})
    assert (await command(window, "create", **GROCERIES))["display"] == "disabled"
    assert not window.assistant_mode.home.carousel.cards
    with tool_turn_context(room_id="another conversation"):
        assert "error" in await command(window, "status")
    engine._disabled_tools = frozenset({"manage_checklist"})
    assert "error" in await command(window, "status")
    result = await engine._handle_tool_call(
        "show_card", {"type": "checklist", "data": {"title": "A", "items": [{"label": "B"}]}}
    )
    assert "error" in json.loads(result)


async def test_setup_advertises_one_list_tool_and_never_offers_it_to_calls(window):
    engine = window._engine
    try:
        for disabled in (False, True):
            settings = {"disabled_tools": '["manage_checklist"]' if disabled else "[]"}
            tools = await engine._setup_tools(settings)
            declared = {t["name"]: t["parameters"].get("properties", {}) for t in tools.builtin}
            assert ("manage_checklist" in declared) is not disabled
            assert "checklist" not in declared["show_card"]["type"]["enum"]
            if not disabled:
                fields = declared["manage_checklist"]
                assert fields["labels"]["type"] == "array"
                assert fields["labels"].get("minItems", 0) == 0
                assert fields["title"].get("minLength", 0) == 0
        engine._call_apps = [("app", "call")]
        assert all(
            t["name"] != "manage_checklist" for t in (await engine._setup_tools({})).builtin
        )
    finally:
        engine._call_apps = []
        await engine._cleanup()


@pytest.mark.parametrize("action", ["add", "remove", "check", "uncheck", "delete"])
def test_show_card_cannot_edit_a_list(action):
    with pytest.raises(ValueError):
        parse_card({"type": "checklist", "action": action, "labels": ["Milk"]})
