"""Full-screen countdown cards work beside music, tasks and the conversation."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from PySide6.QtCore import QPoint, Qt
from roomkit import ToolFailedError

from roomkit_assistant import desktop_tools
from roomkit_assistant.cards.music.model import MusicCard
from roomkit_assistant.cards.timer import controller, service, tools
from roomkit_assistant.conversation_tasks import ConversationTask
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.widgets.main_window import MainWindow


@pytest.fixture
def window(qtbot, monkeypatch):
    monkeypatch.setattr(desktop_tools, "serves", lambda name: name in tools.NATIVE)
    monkeypatch.setattr(controller, "time", lambda: 100.0)
    monkeypatch.setattr(service, "time", lambda: 100.0)
    monkeypatch.setattr(tools, "native", AsyncMock())
    widget = MainWindow()
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)
    widget._header.assistant.click()
    widget._engine._set_state(EngineState.ACTIVE)
    yield widget
    widget._engine._set_state(EngineState.IDLE)


def alarm(key):
    return "started", {"runs_in": "host", "id": key, "label": "Tea", "seconds": 120}


async def test_button_voice_and_session_transitions_share_one_timer(window, monkeypatch):
    engine = window._engine
    mode = window.assistant_mode
    deck = mode.home.carousel
    tools.native.side_effect = [
        alarm(1),
        ("cancel", {"cancelled": {"remaining_seconds": 60}}),
        alarm(2),
        ("cancel", {}),
    ]
    await engine._handle_tool_call("timer_start", {"seconds": 120, "label": "Tea"})
    button = deck.cards["timer:1"]
    assert button.seconds == 120 and button.isVisible() and button.pause_resume.isVisible()
    assert "Tea" in button.accessibleName()
    assert mode.tasks.counts() == (0, 0)
    engine._set_state(EngineState.IDLE)
    monkeypatch.setattr(controller, "time", lambda: 160)
    mode.timers.refresh()
    assert button.seconds == 60
    button.pause_resume.click()
    button.pause_resume.click()
    await asyncio.sleep(0)
    assert button.pause_resume.text() == "Resume" and not mode.timers._tick.isActive()
    assert tools.native.await_count == 2
    mode.home.clock.click()
    assert not button.isVisible() and not mode.home.tasks.isVisible()
    monkeypatch.setattr(controller, "time", lambda: 400)
    monkeypatch.setattr(service, "time", lambda: 400)
    mode.home.clock.click()
    assert button.seconds == 60
    engine._set_state(EngineState.ACTIVE)
    await engine._handle_tool_call("timer_resume", {"id": 1})
    assert deck.cards["timer:1"] is button and button.pause_resume.text() == "Pause"
    assert button.seconds == 60 and button.timer.seconds == 120
    button.cancel.click()
    await asyncio.sleep(0)
    assert tools.native.await_args.args == ("timer_cancel", {"id": 2})
    assert not deck.cards and not mode.timers._tick.isActive()


async def test_swipe_and_expiry_leave_other_cards_alone(window, qtbot, monkeypatch):
    engine = window._engine
    deck = window.assistant_mode.home.carousel
    engine.card_requested.emit(MusicCard(title="Test", source="Radio"))
    engine.conversation_tasks.updated.emit(ConversationTask("work", "room", "Trip", "Plan"))
    tools.native.side_effect = [alarm(1), alarm(2)]
    await engine._handle_tool_call("timer_start", {"seconds": 120})
    await engine._handle_tool_call("timer_start", {"seconds": 120})
    assert deck.selected == "timer:2" and len(deck.cards) == 4
    action = deck.cards["timer:2"].cancel
    origin = action.rect().center()
    qtbot.mousePress(action, Qt.LeftButton, pos=origin)
    qtbot.mouseMove(action, pos=origin - QPoint(40, 0))
    qtbot.mouseRelease(action, Qt.LeftButton, pos=origin - QPoint(110, 0))
    assert deck.selected == MusicCard.id and tools.native.await_count == 2
    monkeypatch.setattr(controller, "time", lambda: 220)
    window.assistant_mode.timers.refresh()
    finished = deck.cards["timer:2"]
    assert finished.seconds == 0 and "Time’s up" in finished.accessibleName()
    assert deck.selected == MusicCard.id
    deck.previous.click()
    assert finished.cancel.text() == "Dismiss" and finished.pause_resume.isHidden()
    finished.cancel.click()
    assert "timer:2" not in deck.cards and tools.native.await_count == 2
    monkeypatch.setattr(controller, "time", lambda: 251)
    window.assistant_mode.timers.refresh()
    assert set(deck.cards) == {MusicCard.id, "work"}


async def test_failed_pause_stays_running_and_cancel_by_voice_closes_card(window):
    tools.native.side_effect = [alarm(4), ToolFailedError("failed"), ("cancel", {})]
    engine = window._engine
    deck = window.assistant_mode.home.carousel
    await engine._handle_tool_call("timer_start", {"seconds": 120})
    button = deck.cards["timer:4"]
    button.pause_resume.click()
    await asyncio.sleep(0)
    assert button.pause_resume.isEnabled() and not button.timer.paused
    assert "Try again" in button.accessibleName()
    await engine._handle_tool_call("timer_cancel", {"id": 4})
    assert not deck.cards


async def test_disabled_controls_cannot_be_triggered_from_cards_or_by_model(window):
    engine = window._engine
    engine._disabled_tools = frozenset({"timer_cancel"})
    window.assistant_mode.timers.configure(engine._disabled_tools)
    tools.native.side_effect = [alarm(1), alarm(2)]
    await engine._handle_tool_call("timer_start", {"seconds": 120})
    deck = window.assistant_mode.home.carousel
    button = deck.cards["timer:1"]
    assert button.pause_resume.isHidden() and button.cancel.isHidden()
    assert "error" in await engine._handle_tool_call("timer_pause", {"id": 1})
    window.assistant_mode.timers.configure(frozenset({"show_card"}))
    await engine._handle_tool_call("timer_start", {"seconds": 120})
    assert not deck.cards and tools.native.await_count == 2
