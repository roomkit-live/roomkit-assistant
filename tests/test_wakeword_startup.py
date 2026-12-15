"""A stalled audio driver cannot prevent the main window from opening."""

from threading import Event, get_ident

from PySide6.QtCore import QObject, Signal

from roomkit_assistant.wakeword import startup
from roomkit_assistant.widgets.main_window import MainWindow


class Wake(QObject):
    error = Signal(str)

    def __init__(self):
        super().__init__()
        self.applied = []

    def apply(self, settings):
        self.applied.append((get_ident(), settings))


def test_blocked_driver_leaves_window_and_chat_responsive(qtbot, monkeypatch):
    window = MainWindow()
    qtbot.addWidget(window)
    wake = Wake()
    audio = startup.WakeStartup(wake)
    audio.waiting_changed.connect(window.set_audio_starting)
    arrived, release = Event(), Event()

    def load():
        arrived.set()
        release.wait(4)

    monkeypatch.setattr(startup, "_load_audio", load)
    window.show()
    audio.apply({"wakeword_enabled": True})
    try:
        qtbot.waitUntil(arrived.is_set)
        qtbot.waitExposed(window)
        assert window.audio_starting
        window._on_start()
        assert not window._start_pending
        window._controls._input.setPlainText("Hello")
        assert window._controls._input.toPlainText() == "Hello"
        audio.apply({"wakeword_enabled": False})
        assert not wake.applied
    finally:
        release.set()
    qtbot.waitUntil(lambda: not window.audio_starting)
    assert wake.applied == [(get_ident(), {"wakeword_enabled": False})]


def test_startup_opens_on_qt_thread_and_skips_disabled_wake_word(qtbot, monkeypatch):
    wake = Wake()
    audio = startup.WakeStartup(wake)
    workers = []
    monkeypatch.setattr(startup, "_load_audio", lambda: workers.append(get_ident()))
    enabled = {"wakeword_enabled": True}
    audio.apply({})
    assert not workers
    audio.apply(enabled)
    qtbot.waitUntil(lambda: len(wake.applied) == 2)
    audio.apply(enabled)
    assert len(workers) == 1 and workers[0] != get_ident()
    assert wake.applied == [(get_ident(), {}), (get_ident(), enabled), (get_ident(), enabled)]


def test_quit_ignores_late_audio_initialization(qtbot, monkeypatch):
    wake = Wake()
    audio = startup.WakeStartup(wake)
    release = Event()
    monkeypatch.setattr(startup, "_load_audio", lambda: release.wait(3))
    with qtbot.waitSignal(audio._loaded):
        audio.apply({"wakeword_enabled": True})
        audio.close()
        release.set()
    assert not wake.applied


def test_audio_failure_is_reported_without_opening_the_microphone(qtbot, monkeypatch):
    def broken():
        raise OSError("Driver unavailable")

    wake = Wake()
    audio = startup.WakeStartup(wake)
    monkeypatch.setattr(startup, "_load_audio", broken)
    with qtbot.waitSignal(wake.error) as error:
        audio.apply({"wakeword_enabled": True})
    assert "Driver unavailable" in error.args[0]
    assert not wake.applied
