"""The Live surface reflects real session events without changing voice controls."""

from PySide6.QtWidgets import QPushButton

from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.widgets.main_window import MainWindow


def test_spoken_choices_share_the_form_and_progress_with_clicks(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(420, 720)
    window.show()
    engine, panel, meter = window._engine, window._interactive, window._vu
    engine._state = EngineState.ACTIVE
    engine.state_changed.emit(engine.state)
    nodes = [
        {"id": "root", "component": "Column", "children": ["budget", "go"]},
        {
            "id": "budget",
            "component": "ChoicePicker",
            "label": "Comment souhaitez-vous gérer le budget du séjour ?",
            "variant": "mutuallyExclusive",
            "value": {"@path": "/budget"},
            "options": [{"label": x, "value": x} for x in ("Confort", "Économie")],
        },
        {
            "id": "go",
            "component": "Button",
            "child": "caption",
            "action": {"event": {"name": "go", "context": {"revision": 1}}},
        },
        {"id": "caption", "component": "Text", "text": "Continuer"},
    ]
    page = {"surfaceId": "trip", "dataModel": {"budget": []}, "components": nodes}
    panel.present({"revision": 1, "messages": [{"createSurface": page}]})
    qtbot.waitUntil(lambda: panel.height() > 460 and panel.isAncestorOf(meter))
    assert window._conversation_stack.isHidden() and panel.immersive
    assert meter.isVisible() and meter.height() <= 28
    assert panel._body.horizontalScrollBar().maximum() == 0
    assert window._controls._live_button.isVisible()
    submit = panel.findChild(QPushButton, "viewSubmit")

    for text, role, final in (("Con", "user", False), ("", "user", True), ("Hi", "other", True)):
        engine.transcription.emit(text, role, final, "")
    assert panel._progress.isHidden() and submit.isEnabled()
    engine.ai_speaking.emit(True)
    engine.transcription.emit("Confort", "user", True, "")
    engine.ai_speaking.emit(False)  # the end of the previous question
    assert panel._progress.isVisible() and panel._progress._timer.isActive()
    assert not submit.isEnabled() and not panel._answered
    assert panel._values == {"budget": []}
    panel.present({"revision": 2, "messages": [{"updateComponents": page}]})
    assert panel._progress.isHidden() and not panel._voice_wait.isActive()
    assert panel.findChild(QPushButton, "viewSubmit").isEnabled()

    engine.transcription.emit("Pourquoi ?", "user", True, "")
    engine.ai_speaking.emit(True)
    engine.ai_speaking.emit(False)
    assert panel._progress.isHidden() and panel.immersive
    window._controls._mute_button.click()
    panel.back_to_chat()
    assert not panel.isAncestorOf(meter) and meter.height() == 68
    assert not window._conversation_stack.isHidden() and meter._muted
    panel._toggle.click()
    assert panel.isAncestorOf(meter) and meter._muted
    engine.speaker_audio_level.emit(0.8)
    meter._tick()
    assert meter._spk_display > 0
    engine.transcription.emit("Une autre idée", "user", True, "")
    engine.voice_turn_finished.emit()
    assert panel._progress.isHidden()
    engine.transcription.emit("Suite", "user", True, "")
    panel._close.click()
    assert not panel._voice_wait.isActive() and not panel.isAncestorOf(meter)
    assert meter.isVisible() and meter.height() == 68
    engine._state = EngineState.IDLE
    engine.state_changed.emit(engine.state)
    assert meter.isHidden() and not meter._timer.isActive()


def test_microphone_mute_preserves_playback_activity(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window._chat.clear()
    window._engine.state_changed.emit(EngineState.ACTIVE)
    assert window._header.isHidden()
    assert not window._info_bar.isHidden()
    assert not window._chat._live_empty.isHidden()

    window._engine.mic_audio_level.emit(0.8)
    window._vu._tick()
    assert window._vu._mic_display > 0
    window._controls._mute_button.click()
    window._engine.mic_audio_level.emit(0.8)
    window._vu._tick()
    assert window._vu._mic_display == 0

    # Muting the microphone never hides an answer that is still playing.
    window._engine.speaker_audio_level.emit(0.6)
    window._vu._tick()
    assert window._vu._spk_display > 0

    window._engine.state_changed.emit(EngineState.STOPPING)
    assert not window._vu._timer.isActive()
    assert not window._controls._live_button.isEnabled()
    window._engine.state_changed.emit(EngineState.IDLE)
    assert not window._header.isHidden()
    assert window._info_bar.isHidden()
    assert window._vu.isHidden()
    assert not window._vu._muted
    assert not window._chat._empty_state.isHidden()


def test_first_words_replace_the_invitation_and_survive_the_end_of_live(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window._chat.clear()
    window._engine._state = EngineState.ACTIVE
    window._engine.transcription.emit("Let's plan a walk.", "user", True, "")
    assert window._chat._live_empty.isHidden()
    assert len(window._chat._bubbles()) == 1
    window._engine.state_changed.emit(EngineState.ERROR)
    assert not window._header.isHidden()
    assert window._chat._bubbles()[0]._raw_text == "Let's plan a walk."
    window._engine._state = EngineState.IDLE
    window._history.new()
    window._engine.state_changed.emit(EngineState.ACTIVE)
    assert window._chat._bubbles() == []


def test_new_turns_preserve_reading_position_until_the_user_returns_to_bottom(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(420, 600)
    window.show()
    window._chat.clear()
    window._engine.state_changed.emit(EngineState.ACTIVE)
    for index in range(12):
        window._chat.add_transcription(
            f"Turn {index}: " + "A longer spoken message. " * 8, "user", True
        )
    scroll = window._chat.verticalScrollBar()
    qtbot.waitUntil(lambda: scroll.maximum() > 0 and scroll.value() == scroll.maximum())
    previous_max = scroll.maximum()
    scroll.setValue(0)
    window._chat.add_transcription("One more thing. " * 12, "user", True)
    qtbot.waitUntil(lambda: scroll.maximum() > previous_max)
    assert scroll.value() == 0
    scroll.setValue(scroll.maximum())
    previous_max = scroll.maximum()
    window._chat.add_transcription("Let's keep going. " * 12, "user", True)
    qtbot.waitUntil(lambda: scroll.maximum() > previous_max and scroll.value() == scroll.maximum())
