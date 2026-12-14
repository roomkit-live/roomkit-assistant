"""Full-screen navigation uses the existing conversation, Live session and Activity."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QAbstractAnimation, QPoint, QPointF, Qt, QTime
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from roomkit_assistant.acp_agents import ACPPermission, ACPTask
from roomkit_assistant.acp_projects import ACPProject
from roomkit_assistant.conversation_tasks import ConversationTask
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.settings import save_settings
from roomkit_assistant.widgets.main_window import MainWindow


@pytest.fixture
def window(qtbot):
    widget = MainWindow()
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)
    return widget


def test_full_screen_clock_and_native_exit_restore_compact_window(window, qtbot, qapp):
    window.resize(420, 690)
    qapp.processEvents()
    bounds = window.geometry()
    home = window.assistant_mode.home
    assert home.isHidden() and not home._timer.isActive()
    assert home._lake.isNull()
    window._header.assistant.click()
    qtbot.waitUntil(lambda: window.isFullScreen() and home.isVisible())
    assert home._timer.isActive() and not home._lake.isNull()
    assert home.clock.text().startswith(QTime.currentTime().toString("HH:mm"))
    assert window._surface.isHidden() and home.tasks.isHidden()
    assert home.geometry() == window.centralWidget().rect()
    assert home.voice.isEnabled() and not home.mic.isEnabled()
    assert window._engine.state == EngineState.IDLE
    original = home._lake.cacheKey()
    home.light.click()
    assert home._lake.cacheKey() != original and not home._lake.isNull()
    home.clock.click()
    assert home.activity.isHidden() and home.chat.isHidden()
    assert home.voice.isVisible() and home.exit.isVisible()
    home.clock.click()
    assert home.activity.isVisible()
    home.exit.click()
    qtbot.waitUntil(lambda: window.geometry() == bounds)
    assert home.isHidden() and not home._timer.isActive()
    assert window.minimumWidth() == window.maximumWidth() == 420
    assert window._surface.isVisible() and window._header.assistant.hasFocus()
    QTest.keyClick(window, Qt.Key_F11)
    qtbot.waitUntil(window.isFullScreen)
    window.showNormal()  # tray activation or the platform's full-screen controls
    qtbot.waitUntil(lambda: home.isHidden() and window.geometry() == bounds)


def test_side_panel_preserves_draft_and_history_navigation(window, qtbot):
    mode = window.assistant_mode
    home = mode.home
    window._controls.set_text_availability("")
    window._controls._input.setPlainText("Do not send this draft")
    window._header.assistant.click()
    qtbot.waitUntil(home.isVisible)
    home.chat.click()
    assert window._controls._input.hasFocus()
    assert window._surface.isVisible() and window._surface.width() == 420
    assert not home.isEnabled() and home.voice.isHidden()
    QTest.keyClick(window._controls._input, Qt.Key_Escape)
    assert window._surface.isHidden() and home.voice.isVisible()
    home.history.click()
    drawer = window._history.drawer
    assert drawer.isVisible()
    QTest.keyClick(drawer._close, Qt.Key_Escape)
    qtbot.waitUntil(drawer.isHidden)
    assert window.isFullScreen() and window._surface.isVisible()
    mode._shade.click()
    assert window._surface.isHidden() and home.isEnabled()
    QTest.keyClick(home.voice, Qt.Key_Escape)
    qtbot.waitUntil(lambda: not window.isFullScreen())
    assert window._controls._input.toPlainText() == "Do not send this draft"
    assert window._engine.state == EngineState.IDLE


async def test_orb_controls_the_same_session_and_keeps_the_draft(window, monkeypatch):
    engine = window._engine
    home = window.assistant_mode.home
    transitions = []
    window.session_active_changed.connect(transitions.append)

    async def start(settings, capture_since, **kwargs):
        assert "text" not in kwargs
        engine._set_state(EngineState.CONNECTING)
        engine._set_state(EngineState.ACTIVE)

    async def stop():
        engine._set_state(EngineState.STOPPING)
        engine._set_state(EngineState.IDLE)

    monkeypatch.setattr(engine, "start", start)
    monkeypatch.setattr(engine, "stop", stop)
    window._controls._input.setPlainText("Later")
    window._header.assistant.click()
    home.voice.click()
    await window._request_task
    assert home.voice.text() == "End Live" and home.mic.isEnabled()
    home.mic.click()
    assert window._controls._mute_button.isChecked() and engine._mic_muted
    engine.mic_audio_level.emit(0.8)
    window._vu._tick()
    assert home.voice.level == 0
    engine.speaker_audio_level.emit(0.7)
    window._vu._tick()
    assert home.voice.level == 0.7
    home.exit.click()
    assert window._engine is engine and transitions == [True]
    assert window._controls._mute_button.isVisible()
    window._info_bar.assistant.click()
    assert home.mic.text() == "Mic muted"
    home.mic.click()
    assert not engine._mic_muted
    home.voice.click()
    await asyncio.sleep(0)
    assert transitions == [True, False] and window.isFullScreen()
    assert home.voice.text() == "Start Live"
    assert window._controls._input.toPlainText() == "Later"


def test_only_an_armed_listener_offers_the_configured_phrase(window, monkeypatch):
    save_settings({"wakeword_phrases": "Bonjour Maison, Allô Salon"})
    mode = window.assistant_mode
    mode.wake = SimpleNamespace(listening=False)
    window._header.assistant.click()
    assert mode.home.voice.text() == "Start Live"
    mode.wake.listening = True
    mode.refresh()
    assert mode.home.voice.text() == "Start Live"
    mic = mode.home.mic
    assert mic.width() == mic.height()
    assert mic.indicator == "#85ffda"
    assert mic.toolTip() == mic.accessibleName() == "Listening for “Bonjour Maison”"
    mode.wake.listening = False
    mode.refresh()
    assert mode.home.voice.text() == "Start Live"
    assert mic.indicator == "#ffffff" and "Bonjour Maison" not in mic.toolTip()
    settings = Mock()
    monkeypatch.setattr(window, "_open_settings", settings)
    mode.home.options.click()
    settings.assert_called_once_with()


def test_quiet_home_shows_counts_and_opens_the_real_task_without_exposing_content(window):
    mode = window.assistant_mode
    board = window._agent_activity
    task = ConversationTask("one", "home", "Private thread", "Sensitive report")
    window._engine.conversation_tasks.updated.emit(task)
    window._header.assistant.click()
    mode.home.clock.click()
    assert mode.home.carousel.isHidden()
    assert mode.home.tasks.isVisible() and mode.home.tasks.text() == "1 task running"
    assert mode.home.activity.unread == 1
    mode.home.tasks.click()
    assert board.isVisible() and "Sensitive report" in board.detail.toPlainText()
    mode._shade.click()
    assert not board.isVisible() and window.isFullScreen()
    window._engine.conversation_tasks.updated.emit(replace(task, status="cancelled"))
    assert mode.home.tasks.isHidden()
    mode.home.activity.click()
    assert board.isVisible() and board.table.topLevelItem(0).text(2) == "Cancelled"


def test_cards_keep_selection_through_progress_panels_and_deletion(window, qtbot):
    home = window.assistant_mode.home
    deck = home.carousel
    board = window._agent_activity
    window._header.assistant.click()
    initial = home.clock.geometry()
    task = ConversationTask("first", "home", "Home", "Read the report")
    other = ConversationTask("other", "work", "Office", "Review files")
    update = window._engine.conversation_tasks.updated.emit
    update(task)
    assert deck.isVisible() and deck.selected == task.id
    assert home.clock.height() < initial.height() and deck.previous.isHidden()
    update(other)
    assert deck.next.isVisible()
    qtbot.mouseClick(deck.cards[other.id], Qt.LeftButton)
    assert deck.selected == other.id
    update(replace(other, steps=4, last_action="read_file"))
    update(replace(task, status="failed", output="Folder unavailable"))
    assert deck.selected == other.id
    assert "4 actions · read file" in deck.cards[other.id].accessibleName()
    assert "Folder unavailable" in deck.cards[task.id].accessibleName()
    update(replace(other, status="completed", output="Two files."))
    qtbot.mouseClick(deck.cards[other.id], Qt.LeftButton)
    assert board.isVisible() and deck.isHidden()
    assert "Two files." in board.detail.toPlainText()
    assert board.table.currentItem().data(0, Qt.UserRole).id == other.id
    window.assistant_mode._shade.click()
    assert deck.isVisible() and deck.selected == other.id
    board.forget("work")
    assert deck.selected == task.id and other.id not in deck.cards
    deck.cards[task.id].action.click()
    assert deck.isHidden() and home.clock.geometry() == initial
    assert board.table.topLevelItemCount() == 1
    update(replace(task, status="failed", output="Folder unavailable"))
    assert deck.isHidden()


def test_result_timeout_only_affects_home_and_never_resets_on_progress(window, monkeypatch):
    from roomkit_assistant.cards.task import controller

    now = 100.0
    monkeypatch.setattr(controller, "monotonic", lambda: now)
    board = window._agent_activity
    deck = window.assistant_mode.home.carousel
    first = ConversationTask("one", "a", "A", "Read", status="completed", output="Done")
    second = ConversationTask("two", "b", "B", "Write")
    board.update_task(first)
    window._header.assistant.click()
    assert deck.isVisible() and "Done" in deck.cards["one"].accessibleName()
    now += 25
    board.update_task(second)
    now += 6
    window.assistant_mode.tasks.expire()
    assert list(deck.cards) == ["two"]
    board.update_task(replace(second, status="cancelled"))
    assert list(deck.cards) == ["two"] and deck.cards["two"].action.text() == "Hide"
    now += 31
    window.assistant_mode.tasks.expire()
    assert deck.isHidden() and board.table.topLevelItemCount() == 2
    assert window.assistant_mode.home.activity.unread == 2


def test_drag_keyboard_and_trackpad_never_stop_a_task_or_steal_chat_keys(window, qtbot):
    home = window.assistant_mode.home
    deck = home.carousel
    stopped = []
    window._agent_activity.cancel_requested.connect(stopped.append)
    for key in ("one", "two", "three"):
        window._agent_activity.update_task(ConversationTask(key, key, key, "Check"))
    window._header.assistant.click()
    action = deck.cards["one"].action
    origin = action.rect().center()
    qtbot.mousePress(action, Qt.LeftButton, pos=origin)
    qtbot.mouseMove(action, pos=origin - QPoint(40, 0))
    qtbot.mouseRelease(action, Qt.LeftButton, pos=origin - QPoint(110, 0))
    assert deck.selected == "two" and not stopped and deck.isVisible()
    qtbot.waitUntil(lambda: deck._offset == 0)
    QTest.keyClick(home.voice, Qt.Key_Right)
    assert deck.selected == "three"
    QTest.keyClick(home.voice, Qt.Key_Left)
    assert deck.selected == "two"

    def wheel(phase, dx):
        event = QWheelEvent(
            QPointF(18, 20),
            QPointF(18, 20),
            QPoint(dx, 0),
            QPoint(),
            Qt.NoButton,
            Qt.NoModifier,
            phase,
            False,
        )
        QApplication.sendEvent(deck.cards[deck.selected], event)

    wheel(Qt.ScrollBegin, -25)
    wheel(Qt.ScrollUpdate, -30)
    wheel(Qt.ScrollUpdate, -90)
    wheel(Qt.ScrollMomentum, -100)
    assert deck.selected == "three"
    deck.next.click()
    assert deck.selected == "one" and not stopped
    window._controls.set_text_availability("")
    home.chat.click()
    field = window._controls._input
    field.setPlainText("Check this")
    QTest.keyClick(field, Qt.Key_Right)
    assert deck.selected == "one" and field.textCursor().position() == 1


async def test_review_opens_only_the_selected_permission_and_never_answers_it(window, qtbot):
    project = ACPProject("roomkit-code", "dev", "/example/project")
    engine = window._engine
    deck = window.assistant_mode.home.carousel
    window._header.assistant.click()
    requests = []
    for key in ("first", "second"):
        task = ACPTask(key, key, f"child-{key}", project, "Review code")
        engine.acp_activity.emit(task)
        assert deck.cards[key].action.isHidden()
        request = ACPPermission(
            project,
            "Allow shell?",
            {"command": "git status"},
            asyncio.get_running_loop().create_future(),
            task,
        )
        requests.append(request)
        engine.acp_permission.emit(request)
    assert len(deck.cards) == 2
    assert "Needs approval" in deck.cards["second"].accessibleName()
    deck.next.click()
    deck.cards["second"].click()
    card = window._acp_permissions.currentWidget()
    assert card.isVisible() and card.request is requests[1] and deck.isHidden()
    assert all(not r.future.done() for r in requests)
    qtbot.mouseClick(card.findChild(QPushButton, "allowOnce"), Qt.LeftButton)
    await asyncio.sleep(0)
    assert requests[1].future.result() and not requests[0].future.done()
    window.assistant_mode._shade.click()
    assert deck.selected == "second" and deck.cards["second"].card.status == "running"
    requests[0].future.cancel()
    await asyncio.sleep(0)
    assert window.assistant_mode.tasks.counts() == (2, 0)


def test_live_only_cards_use_public_progress_and_end_with_the_session(window):
    from roomkit_assistant.task_progress import _Progress

    engine = window._engine
    mode = window.assistant_mode
    deck = mode.home.carousel
    window._header.assistant.click()
    engine._set_state(EngineState.CONNECTING)
    engine._set_state(EngineState.ACTIVE)
    live = _Progress("spoken", engine._room_id, "background", "Check the train times")
    live.current["tool"] = "read timetable"
    active = engine._task_progress._active
    active[live.id] = live
    active["other"] = _Progress("other", "other-room", "background", "Unrelated")
    engine.session_notice.emit("Working in the background")
    assert list(deck.cards) == [live.id]
    button = deck.cards[live.id]
    assert "read timetable" in button.accessibleName() and button.action.isHidden()
    live.plan = {"total": 4, "completed": 2, "in_progress": ["Check connections"]}
    mode._tick()
    assert "2/4 steps · Check connections" in button.accessibleName()
    engine._task_progress._finish(live, "completed")
    mode._tick()
    assert "Completed" in button.accessibleName() and "Open chat" in button.accessibleName()
    button.click()
    assert window._surface.isVisible() and window._agent_activity.isHidden()
    mode._shade.click()
    engine._set_state(EngineState.IDLE)
    assert deck.isHidden() and not deck.cards
    engine._set_state(EngineState.CONNECTING)
    engine._set_state(EngineState.ACTIVE)
    assert not deck.cards
    engine._set_state(EngineState.IDLE)


async def test_approval_without_an_activity_row_is_still_reviewable(window):
    project = ACPProject("roomkit-code", "dev", "/example/project")
    request = ACPPermission(project, "read", {"path": "notes.txt"}, asyncio.Future())
    window._engine.acp_permission.emit(request)
    window._header.assistant.click()
    deck = window.assistant_mode.home.carousel
    assert deck.isVisible() and window.assistant_mode.tasks.counts() == (0, 1)
    deck.cards[deck.selected].click()
    card = window._acp_permissions.currentWidget()
    assert card.isVisible() and card.request is request and not request.future.done()
    request.future.cancel()
    await asyncio.sleep(0)


def test_live_captions_follow_the_spoken_bubble_and_clear_after_the_turn(window, qtbot, qapp):
    home = window.assistant_mode.home
    captions = home.captions
    engine = window._engine
    window._header.assistant.click()
    qapp.processEvents()
    clock = home.clock.geometry()
    engine._set_state(EngineState.ACTIVE)
    assert captions.isVisible() and captions.status == "Listening"
    engine.user_speaking.emit(True)
    engine.transcription.emit("Where is", "user", False, "")
    assert captions.text == "Where is" and home.clock.compact
    engine.user_speaking.emit(False)
    engine.transcription.emit("Where is the lake?", "user", True, "")
    assert captions.text == "Where is the lake?" and captions.status == "Thinking"
    assert captions._pulse.isActive()
    engine.ai_speaking.emit(True)
    engine.transcription.emit("Fol", "assistant", False, "")
    assert captions.text == "Fol"
    engine.transcription.emit("Follow the trail [pause] north.", "assistant", True, "")
    assert captions.text == "Follow"
    assert captions.status == "Speaking" and not captions._pulse.isActive()
    assert captions.context == "Where is the lake?"
    reply = window._chat._last_assistant_bubble
    reply._stream_tick()
    assert captions.text == "Follow the" and reply._label.text() == captions.text
    engine.ai_speaking.emit(False)
    qtbot.waitUntil(lambda: captions.text == "Follow the trail north.")
    assert "[pause]" in reply.text()
    captions._settle.start(1)
    qtbot.waitUntil(lambda: not captions.text)
    assert home.clock.geometry() == clock and not home.clock.compact
    assert captions.status == "Listening" and engine.state == EngineState.ACTIVE
    engine._set_state(EngineState.IDLE)
    assert captions.isHidden() and not captions._settle.isActive()


@pytest.mark.parametrize("mode", ["cut", "overlap", "early_final"])
def test_old_words_do_not_cover_the_next_live_question(window, mode):
    engine = window._engine
    home = window.assistant_mode.home
    window._header.assistant.click()
    engine._set_state(EngineState.ACTIVE)
    engine.ai_speaking.emit(True)
    engine.transcription.emit(
        "Some old answer still playing", "assistant", mode == "early_final", ""
    )
    previous = window._chat._last_assistant_bubble
    assert home.captions.text == "Some"
    if mode == "cut":
        engine.reply_interrupted.emit(100)
    elif mode == "overlap":
        engine.reply_talked_over.emit()
    engine.ai_speaking.emit(False)
    engine.user_speaking.emit(True)
    assert not home.captions.text and home.clock.compact
    assert home.clock.reveal.state() == QAbstractAnimation.Stopped
    engine.transcription.emit("How far?", "user", True, "")
    previous._stream_tick()
    assert home.captions.text == "How far?" and home.captions.status == "Thinking"
    engine.transcription.emit("Five kilometres.", "assistant", False, "")
    assert home.captions.text == "Five"
    engine._set_state(EngineState.STOPPING)
    engine.transcription.emit("Late", "assistant", True, "")
    engine._set_state(EngineState.IDLE)
    assert home.captions.isHidden() and not home.captions.text
    assert not home.captions.context and not home.captions._pulse.isActive()


@pytest.mark.parametrize("reply_final", [True, False])
def test_late_question_final_updates_context_during_playback(window, reply_final):
    engine = window._engine
    home = window.assistant_mode.home
    window._header.assistant.click()
    engine._set_state(EngineState.ACTIVE)
    engine.user_speaking.emit(True)
    assert not home.clock.compact
    engine.transcription.emit("Is it", "user", False, "")
    engine.ai_speaking.emit(True)
    engine.transcription.emit("Yes, it is.", "assistant", reply_final, "")
    captions = home.captions
    assert captions.text == "Yes," and captions.context == "Is it"
    engine.transcription.emit("Is it open?", "user", True, "")
    assert captions.context == "Is it open?" and not captions._settle.isActive()
    window._chat._last_assistant_bubble._stream_tick()
    assert captions.text == "Yes, it"
    engine._set_state(EngineState.IDLE)


def test_live_tools_show_only_names_and_survive_parallel_completion(window, qtbot):
    from roomkit_assistant.tool_events import ToolCall, ToolResult

    engine = window._engine
    home = window.assistant_mode.home
    window._header.assistant.click()
    engine._set_state(EngineState.ACTIVE)
    engine.transcription.emit("What time is it in Tokyo?", "user", True, "")
    engine.tool_started.emit(ToolCall("a", "web_search", '{"query":"private"}'))
    engine.tool_started.emit(ToolCall("b", "get_current_time", "{}", intent="sensitive"))
    captions = home.captions
    assert captions.status == "Local time  +1" and captions._pulse.isActive()
    assert not captions._settle.isActive()
    engine.tool_finished.emit(ToolResult("b", "completed", "secret"))
    assert captions.accessibleName() == "Web search · What time is it in Tokyo?"
    engine.tool_finished.emit(ToolResult("b", "failed", "late"))
    assert captions.status == "Web search"
    engine.tool_finished.emit(ToolResult("a", "failed", "another secret"))
    assert captions.accessibleName() == "Web search · Failed · What time is it in Tokyo?"
    captions._feedback.start(1)
    qtbot.waitUntil(lambda: captions.status == "Thinking")
    engine._set_state(EngineState.IDLE)
    assert captions.isHidden() and not captions.accessibleName()


def test_live_captions_keep_cards_and_respect_quiet_mode_mute_and_panels(window):
    home = window.assistant_mode.home
    captions = home.captions
    engine = window._engine
    engine._set_state(EngineState.ACTIVE)
    engine.transcription.emit("Get the report", "user", True, "")
    assert not captions._pulse.isActive()
    window._info_bar.assistant.click()
    assert captions.text == "Get the report" and captions._pulse.isActive()
    for key in ("one", "two"):
        engine.conversation_tasks.updated.emit(ConversationTask(key, key, key, "Report"))
    assert home.carousel.isVisible() and captions.isVisible() and captions.compact
    assert not captions.geometry().intersects(home.carousel.geometry())
    assert not captions.geometry().intersects(home.clock.geometry())
    home.carousel.next.click()
    home.clock.click()
    assert home.carousel.isHidden() and captions.isHidden() and not captions._pulse.isActive()
    home.clock.click()
    home.chat.click()
    assert captions.isHidden() and not captions._pulse.isActive()
    window.assistant_mode._shade.click()
    assert captions.isVisible() and home.carousel.selected == "two"
    engine.transcription.emit("Hello", "user", False, "")
    engine.transcription.emit("Guest", "other", True, "Speaker B")
    assert not captions.text
    home.mic.click()
    assert captions.status == "Mic muted"
    engine.transcription.emit("Late user speech", "user", True, "")
    assert not captions.text
    engine.transcription.emit("Okay", "assistant", True, "")
    assert captions.text == "Okay"
    engine._set_state(EngineState.IDLE)
    assert home.carousel.isVisible() and not captions.isVisible()
    assert home.carousel.selected == "two"


def test_typed_conversation_never_appears_over_the_full_screen_clock(window):
    engine = window._engine
    home = window.assistant_mode.home
    window._header.assistant.click()
    engine._text_request = "Private"
    engine._set_state(EngineState.ACTIVE)
    engine.transcription.emit("Private", "user", True, "")
    engine.transcription.emit("Written response", "assistant", True, "")
    assert home.captions.isHidden() and not home.captions.text and not home.clock.compact
    engine._set_state(EngineState.READY)
    engine._text_request = None
    engine._set_state(EngineState.IDLE)
