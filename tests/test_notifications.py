"""Personal alerts use real SQLite receipts, the Qt drawer and the engine tool router."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from PySide6.QtCore import Qt

from roomkit_assistant.cards.base import CardButton
from roomkit_assistant.conversation_tasks import ConversationTask
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.event_sources import Observation
from roomkit_assistant.follow_ups.model import FollowUp, Proposal
from roomkit_assistant.notification_tool import NAME, TOOL
from roomkit_assistant.settings import save_settings
from roomkit_assistant.toolset import SESSION_TOOLS
from roomkit_assistant.widgets.main_window import MainWindow


def deliver(window, title, when=None):
    at = when or datetime.now(UTC)
    rule = Proposal(
        title=title,
        resource="https://example.org/tickets",
        measure=title,
        reading_unit="CAD",
        threshold=38.99,
        comparison="changed",
    )
    before = FollowUp(proposal=rule, started=at - timedelta(hours=1), due=at)
    item = FollowUp(
        proposal=rule, started=before.started, due=None, checked=at, state="matched", value=35
    )
    assert window.follow_ups.store.insert(before)
    assert window.follow_ups.store.replace(before, item)
    window.follow_ups.matched.emit(item)
    return item


@pytest.fixture
async def window(qtbot, monkeypatch):
    win = MainWindow()
    qtbot.addWidget(win)
    monkeypatch.setattr(win._engine, "_finalize_event_loop", AsyncMock())
    win.show()
    qtbot.waitExposed(win)
    yield win
    win._engine._set_state(EngineState.IDLE)
    await win.shutdown()


def test_a_burst_of_events_never_deletes_a_saved_alert(window, monkeypatch):
    monkeypatch.setattr("roomkit_assistant.widgets.event_inbox.LIMIT", 3)
    inbox = window._agent_activity.inbox
    deliver(window, "Park admission")
    for number in range(6):
        inbox.receive(Observation("desktop", f"New file {number}", "a.pdf", ""))
    assert [e.title for e in inbox._events()] == ["New file 5", "New file 4", "Park admission"]
    assert inbox.unread_count == 3

    # Alerts alone over the limit: the oldest leaves the list, not the store.
    for title in ("Concert", "Train", "Hotel"):
        deliver(window, title)
    assert [e.title for e in inbox.notifications()] == ["Hotel", "Train", "Concert"]
    assert len(window.follow_ups.store.notifications()) == 4
    inbox.dismiss.click()
    assert len(window.follow_ups.store.notifications()) == 3


def test_card_pages_open_one_result_then_restore_badges(window, qtbot, qapp):
    deliver(window, "Park admission")
    deliver(window, "Concert tickets")
    ui = window.assistant_mode
    window._header.assistant.click()
    home = ui.home
    inbox = window._agent_activity.inbox
    card = ui.alerts.card
    qtbot.waitUntil(card.isVisible)
    assert home.activity.unread == 2 and card.pages() == 2
    assert "Concert tickets" in card.accessibleName()
    card.forward.click()
    assert "Park admission" in card.accessibleName()
    assert "38.99 → 35 CAD" in card.accessibleName()
    assert inbox.unread_count == 2
    card.click()
    qtbot.waitUntil(inbox.isVisible)
    assert "Park admission" in inbox.detail.toPlainText()
    assert home.activity.unread == 1
    assert inbox.toggle_read.text() == "Mark unread"
    inbox.toggle_read.click()
    assert home.activity.unread == 2
    inbox.toggle_read.click()
    deliver(window, "Train tickets")
    assert "Park admission" in inbox.detail.toPlainText()
    assert home.activity.unread == 2
    window.event_sources.observed.emit(Observation("desktop", "New file", "private.pdf", ""))
    next_window = MainWindow()
    qtbot.addWidget(next_window)
    restored = next_window._agent_activity.inbox
    assert restored.items.count() == 3
    assert restored.unread_count == next_window.assistant_mode.home.activity.unread == 2
    assert next_window._header._history.badge.text() == "2"
    assert not restored.is_unread(restored.notifications()[-1])
    assert next_window.assistant_mode.alerts.card.alert.title == "Train tickets"
    restored.read_all.click()
    assert restored.unread_count == 0
    assert not any(unread for _, unread in next_window._engine.notifications.recent())
    restored.dismiss.click()
    assert len(next_window._engine.notifications.recent()) == 2
    restored.dismiss_all()
    assert not next_window._engine.notifications.recent()
    assert len(next_window.follow_ups.store.entries()) == 3


def test_compact_activity_shows_the_result_and_follow_up_in_place(window, qtbot, qapp):
    bounds = window.geometry()
    deliver(window, "First")
    deliver(window, "Second")
    board = window._agent_activity
    inbox = board.inbox
    board.open_activity()
    qtbot.waitUntil(inbox.card.isVisible)
    assert inbox.status.text() == "1 unread"
    assert inbox.read_all.isVisible()
    assert inbox.items.isPersistentEditorOpen(inbox.items.item(0))
    target = inbox.items.item(1)
    qtbot.mouseClick(
        inbox.items.viewport(), Qt.LeftButton, pos=inbox.items.visualItemRect(target).center()
    )
    qapp.processEvents()
    assert inbox.items.isPersistentEditorOpen(target)
    assert not inbox.items.isPersistentEditorOpen(inbox.items.item(0))
    assert "First" in inbox.detail.toPlainText()
    assert inbox.status.text() == "All read" and inbox.read_all.isHidden()
    assert inbox.card.preview.isHidden()
    assert inbox.card.geometry().contains(inbox.items.visualItemRect(target).center())
    assert inbox.card.height() >= inbox.card.sizeHint().height()
    inbox.toggle_read.click()
    assert inbox.card.unread.isVisible() and inbox.read_all.isVisible()
    inbox.read_all.click()
    assert inbox.card.unread.isHidden()
    ui = window.assistant_mode
    assert ui.alerts.key not in ui.home.carousel.cards
    inbox.card.preview.click()  # Even a stale activation must not switch modes.
    assert not window.isFullScreen()
    inbox.edit.click()
    assert window._automations.isVisible() and not window.isFullScreen()
    window._automations._close.click()
    assert board.isVisible() and "First" in inbox.detail.toPlainText()
    board._close.click()
    qtbot.waitUntil(board.isHidden)
    assert window.geometry() == bounds and window._controls.isEnabled()


def test_full_screen_activity_can_reopen_a_read_alert(window, qtbot):
    deliver(window, "First")
    deliver(window, "Second")
    board = window._agent_activity
    inbox = board.inbox
    ui = window.assistant_mode
    window._header.assistant.click()
    ui.home.activity.click()
    qtbot.waitUntil(inbox.card.preview.isVisible)
    inbox.items.setCurrentRow(1)
    inbox.card.preview.click()
    qtbot.waitUntil(ui.alerts.card.isVisible)
    assert window.isFullScreen() and board.isHidden()
    assert ui.alerts.card.current and ui.alerts.card.alert.title == "First"
    assert inbox.unread_count == 0
    window.event_sources.observed.emit(Observation("desktop", "New file", "receipt.pdf", ""))
    assert ui.alerts.card.isVisible() and ui.alerts.card.alert.title == "First"
    ui.alerts.card.click()
    assert board.isVisible() and "First" in inbox.detail.toPlainText()
    assert inbox.unread_count == 0


@pytest.mark.parametrize("escape", [False, True])
def test_close_alert_details_returns_to_the_same_card_without_chat(window, qtbot, escape):
    deliver(window, "Park")
    deliver(window, "Train")
    ui = window.assistant_mode
    board = window._agent_activity
    window._header.assistant.click()
    card = ui.alerts.card
    qtbot.waitUntil(card.isVisible)
    card.forward.click()
    card.click()
    qtbot.waitUntil(board.isVisible)
    assert board.inbox.card.preview.isHidden()
    assert abs(window._surface.geometry().center().x() - ui.rect().center().x()) <= 1
    assert board.geometry() == window._surface.rect()
    assert not window._controls.isEnabled()
    board.inbox.edit.click()
    assert window._automations.isVisible()
    window._automations._close.click()
    assert board.isVisible() and board.inbox.edit.hasFocus()
    if escape:
        qtbot.keyClick(board.inbox.edit, Qt.Key_Escape)
    else:
        board._close.click()
    qtbot.waitUntil(board.isHidden)
    assert window.isFullScreen() and window._surface.isHidden()
    assert ui.home.isEnabled() and ui.home.voice.isVisible()
    assert card.isVisible() and card.alert.title == "Park"
    assert board.inbox.unread_count == 1


def test_close_details_of_last_alert_keeps_it_until_dismissal(window, qtbot):
    deliver(window, "Train")
    ui = window.assistant_mode
    board = window._agent_activity
    window._header.assistant.click()
    qtbot.waitUntil(ui.alerts.card.isVisible)
    ui.alerts.card.click()
    assert ui.home.activity.unread == 0
    ui._shade.click()
    assert ui.alerts.card.isVisible() and window._surface.isHidden()
    ui.alerts.card.dismiss.click()
    assert ui.alerts.card.isHidden()
    ui.home.activity.click()
    assert board.inbox.card.preview.isVisible()
    board.inbox.card.preview.click()
    assert ui.alerts.card.isVisible() and window._surface.isHidden()


def test_native_exit_during_activity_leaves_a_normal_compact_drawer(window, qtbot):
    deliver(window, "Train")
    ui = window.assistant_mode
    board = window._agent_activity
    window._header.assistant.click()
    qtbot.waitUntil(ui.home.activity.isVisible)
    ui.home.activity.click()
    assert board.inbox.card.preview.isVisible()
    window.showNormal()
    qtbot.waitUntil(ui.home.isHidden)
    assert board.isVisible() and board.inbox.card.preview.isHidden()
    board._close.click()
    qtbot.waitUntil(board.isHidden)
    assert window._controls.isVisible() and not window.isFullScreen()


def test_task_details_close_to_home_and_history_keeps_its_own_back_path(window, qtbot):
    board = window._agent_activity
    board.update_task(ConversationTask("task", "one", "Reports", "Read the report"))
    home = window.assistant_mode.home
    window._header.assistant.click()
    qtbot.waitUntil(home.carousel.isVisible)
    home.carousel.cards["task"].click()
    assert board.isVisible() and board.tasks_tab.isChecked()
    board._close.click()
    assert window._surface.isHidden() and home.carousel.isVisible()
    home.history.click()
    drawer = window._history.drawer
    drawer._activity.click()
    board._close.click()
    assert drawer.isVisible() and drawer._activity.hasFocus()
    assert window._surface.mask().isEmpty()


def test_bell_close_returns_home_but_draft_intentionally_opens_chat(window, qtbot):
    deliver(window, "Park")
    ui = window.assistant_mode
    board = window._agent_activity
    window._header.assistant.click()
    ui.home.activity.click()
    board._close.click()
    qtbot.waitUntil(board.isHidden)
    assert window._surface.isHidden() and ui.home.isEnabled()
    ui.home.activity.click()
    board.inbox.ask.click()
    qtbot.waitUntil(window._controls._input.isVisible)
    assert "Park" in window._controls._input.toPlainText()
    assert window._surface.geometry().right() == ui.rect().right()
    assert window._controls.isEnabled() and not ui.home.isEnabled()
    ui._shade.click()
    assert window._surface.isHidden()
    ui.home.exit.click()
    qtbot.waitUntil(lambda: not window.isFullScreen())
    board.open_activity()
    assert board.inbox.card.preview.isHidden()
    board._close.click()
    qtbot.waitUntil(board.isHidden)
    assert not window.isFullScreen() and window._controls.isVisible()


def test_inline_actions_follow_selection_deletion_and_settings(window, qtbot, qapp):
    board = window._agent_activity
    inbox = board.inbox
    deliver(window, "Concert")
    window._header.assistant.click()
    window.assistant_mode.home.activity.click()
    qtbot.waitUntil(inbox.card.preview.isVisible)
    save_settings({"disabled_tools": '["show_card"]'})
    window.assistant_mode._card_settings()
    assert inbox.card.preview.isHidden()
    save_settings({"disabled_tools": "[]"})
    window.assistant_mode._card_settings()
    inbox.card.preview.click()
    assert window.assistant_mode.alerts.card.isVisible()
    window.assistant_mode.home.activity.click()
    inbox.dismiss.click()
    qapp.processEvents()
    assert board.empty.isVisible()
    inbox.receive(Observation("desktop", "Download", "<b>private</b>.pdf", ""))
    qtbot.waitUntil(inbox.card.isVisible)
    assert inbox.card.preview.isHidden()
    assert "<b>private</b>.pdf" in inbox.detail.toPlainText()
    inbox.dismiss_all()
    qapp.processEvents()
    deliver(window, "Train")
    assert inbox.card.preview.isVisible() and "Train" in inbox.detail.toPlainText()


def test_card_hide_keeps_unread_and_does_not_replace_approval(window):
    window._header.assistant.click()
    mode = window.assistant_mode
    deck = mode.home.carousel
    pending = CardButton(deck)
    pending.priority = True
    deck.add("approval", pending)
    deliver(window, "Passes")
    assert deck.selected == "approval"
    deck.remove("approval")
    mode.alerts.card.dismiss.click()
    assert not deck.cards
    assert mode.home.activity.unread == 1
    window.event_sources.observed.emit(Observation("desktop", "New file", "local.pdf", ""))
    assert not deck.cards
    deliver(window, "Another pass")
    assert mode.alerts.card.pages() == 2
    window._engine._call_apps = ["call"]
    window._engine._set_state(EngineState.ACTIVE)
    assert not deck.cards
    window._engine._call_apps = []
    window._engine._set_state(EngineState.IDLE)
    assert mode.alerts.card.isVisible()
    save_settings({"disabled_tools": '["show_card"]'})
    mode._card_settings()
    assert not deck.cards and mode.home.activity.unread == 3


async def test_local_yesterday_and_read_filter_return_real_alerts_only(window):
    pytest.importorskip("roomkit_tools.watches")
    yesterday = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
        days=1
    )
    deliver(window, "Older", (yesterday - timedelta(seconds=1)).astimezone(UTC))
    yesterday_item = deliver(window, "Yesterday", yesterday.astimezone(UTC))
    deliver(window, "Today")
    window.event_sources.observed.emit(Observation("desktop", "New file", "private.pdf", ""))
    window._header.assistant.click()
    window._agent_activity.inbox.read_all.click()
    assert not window.assistant_mode.home.carousel.cards
    engine = window._engine
    engine._room_id = "personal"
    tools = await engine._setup_tools({})
    assert NAME in {t["name"] for t in tools.builtin}
    assert NAME in SESSION_TOOLS
    engine._set_state(EngineState.ACTIVE)
    call = engine._handle_tool_call
    raw = await call(NAME, {"since": "yesterday"})
    reply = json.loads(raw)
    assert "private.pdf" not in raw
    assert [n["title"] for n in reply["notifications"]] == ["Today", "Yesterday"]
    assert reply["notifications"][1]["received_local"].startswith(yesterday.date().isoformat())
    assert window.assistant_mode.alerts.card.pages() == 2
    assert json.loads(await call(NAME, {"since": "today"}))["total"] == 1
    assert json.loads(await call(NAME, {"unread_only": True}))["total"] == 0
    assert "error" in json.loads(await call(NAME, {"since": "bad"}))
    assert window.follow_ups.store.replace(yesterday_item, None)
    assert json.loads(await call(NAME, {"since": "yesterday"}))["total"] == 1


async def test_tool_privacy_and_no_side_effects(window, monkeypatch):
    deliver(window, "Private offer")
    engine = window._engine
    engine._room_id = "personal"
    engine._set_state(EngineState.ACTIVE)
    window.assistant_mode.alerts.card.dismiss.click()
    call = engine._handle_tool_call
    assert "Private offer" in await call(NAME, {})
    assert window._agent_activity.inbox.unread_count == 1
    for tool in ("list_notifications", "manage_watches"):
        save_settings({"disabled_tools": json.dumps([tool])})
        assert "error" in json.loads(await call(NAME, {}))
    save_settings({"disabled_tools": "[]"})
    engine._event_started = True
    assert "error" in json.loads(await call(NAME, {}))
    assert NAME not in {t["name"] for t in (await engine._setup_tools({})).builtin}
    engine._event_started = False
    engine._call_apps = ["call"]
    assert "error" in json.loads(await call(NAME, {}))
    engine._call_apps = []
    monkeypatch.setattr("roomkit.tools.context.current_tool_room_id", lambda: "other")
    assert "error" in json.loads(await call(NAME, {}))


def test_gemini_schema():
    from roomkit.providers.gemini.realtime_config import build_live_config

    config = build_live_config("gemini-4-live", tools=[TOOL])
    assert config.tools[0].function_declarations[0].name == NAME
