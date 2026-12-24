"""Closing the window on macOS leaves the app running; its Dock icon opens it again."""

import sys

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QSystemTrayIcon

from roomkit_assistant import app as app_module
from roomkit_assistant import mac_dock
from roomkit_assistant.tray import TrayService
from roomkit_assistant.widgets.main_window import MainWindow


class _App:
    closing = False
    dock_handler = None


class _Tray:
    def __init__(self):
        self.explained = 0

    def on_window_closed(self):
        self.explained += 1


@pytest.fixture
def window(qapp):
    w = MainWindow()
    yield w
    w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.fixture
def mac(window, monkeypatch, qtbot):
    """The window wired as on macOS; ``click()`` is a click on the Dock icon."""
    clicks = []
    monkeypatch.setattr(mac_dock, "on_reopen", lambda callback: clicks.append(callback) or "kept")
    monkeypatch.setattr(app_module, "_CLOSE_HINT_DELAY_MS", 1)
    app, tray = _App(), _Tray()
    app_module._wire_mac_window(app, window, tray)
    qtbot.waitUntil(lambda: app.dock_handler == "kept")
    return app, tray, clicks[0]


async def test_a_dock_click_opens_the_closed_window_where_it_was(window, mac):
    _, _, click = mac
    window.show()
    window.move(120, 90)
    before = window.geometry()
    window.close()
    assert not window.isVisible()

    click()

    assert window.isVisible() and window.geometry() == before
    window.showMinimized()
    click()
    assert not window.isMinimized()


async def test_a_dock_click_leaves_an_open_or_quitting_window_alone(window, mac, monkeypatch):
    app, _, click = mac
    shown = []
    monkeypatch.setattr(app_module, "_show_window", shown.append)
    window.show()
    click()
    window.close()
    app.closing = True
    click()
    assert not shown


async def test_the_first_close_alone_says_the_app_goes_on(window, mac, qtbot):
    _, tray, click = mac
    window.show()
    window.close()
    qtbot.waitUntil(lambda: tray.explained == 1)
    click()
    window.close()
    qtbot.wait(30)
    assert tray.explained == 1


async def test_quitting_closes_the_window_without_a_word(window, mac, qtbot):
    app, tray, _ = mac
    window.show()
    window.close()  # Cmd+Q closes the windows, then quits
    app.closing = True
    qtbot.wait(30)
    assert tray.explained == 0
    assert not app_module.load_setting("window_close_explained")


async def test_the_close_shortcut_closes_the_window(window, mac):
    window.show()
    keys = QKeySequence(QKeySequence.StandardKey.Close)  # Cmd+W
    (close,) = [s for s in window.findChildren(QShortcut) if s.key() == keys]
    close.activated.emit()
    assert not window.isVisible()


@pytest.mark.parametrize("native", [True, False])
def test_a_click_on_the_first_close_message_opens_the_window(qapp, monkeypatch, qtbot, native):
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *args: None)
    monkeypatch.setattr("roomkit_assistant.tray._has_notification_host", lambda: native)
    service = TrayService()
    opened, activity = [], []
    service.show_action.triggered.connect(lambda: opened.append(True))
    service.activity_requested.connect(lambda: activity.append(True))

    service.on_window_closed()
    if native:
        service._on_message_clicked()
    else:
        banner = service._event_banner
        qtbot.addWidget(banner)
        if sys.platform == "darwin":  # shown there only; other systems' fonts are wider
            assert "…" not in banner.title.text() + banner.detail.text()
        banner.activated.emit()
    assert opened == [True] and not activity


@pytest.mark.parametrize(("platform", "opens"), [("darwin", 0), ("win32", 1), ("linux", 1)])
def test_a_menu_bar_click_opens_the_menu_alone_on_macos(qapp, monkeypatch, platform, opens):
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", platform)
        service = TrayService()
    opened = []
    service.show_action.triggered.connect(lambda: opened.append(True))
    service._tray.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    assert len(opened) == opens
    service.show_action.trigger()  # the menu's own entry works everywhere
    assert len(opened) == opens + 1


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple events")
def test_a_reopen_event_reaches_the_callback(qapp, caplog):
    kit = pytest.importorskip("AppKit")
    manager = kit.NSAppleEventManager.sharedAppleEventManager()
    calls = []

    def callback():
        calls.append(True)
        raise RuntimeError("the window is gone")

    event = kit.NSAppleEventDescriptor.appleEventWithEventClass_eventID_targetDescriptor_returnID_transactionID_(  # noqa: E501
        mac_dock._CORE_EVENT,
        mac_dock._REOPEN,
        kit.NSAppleEventDescriptor.currentProcessDescriptor(),
        -1,
        0,
    )
    handler = mac_dock.on_reopen(callback)
    try:
        event.sendEventWithOptions_timeout_error_(kit.NSAppleEventSendNoReply, 5, None)
    finally:
        manager.removeEventHandlerForEventClass_andEventID_(mac_dock._CORE_EVENT, mac_dock._REOPEN)
    assert handler is not None and calls == [True]
    assert "Could not open the window" in caplog.text
