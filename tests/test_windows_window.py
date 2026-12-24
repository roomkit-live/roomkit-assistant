"""On Windows the app goes on near the clock: started again it shows its window, and
the ways to quit it are said."""

from __future__ import annotations

import os
import runpy
import subprocess
import sys

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QDialog, QSystemTrayIcon, QVBoxLayout

from roomkit_assistant import app as app_module
from roomkit_assistant import windows_instance
from roomkit_assistant.tray import TrayService
from roomkit_assistant.widgets.main_window import MainWindow
from roomkit_assistant.widgets.settings import about_page


class _App:
    closing = False


class _Tray:
    explained = 0

    def on_window_closed(self):
        self.explained += 1


class _Running:
    already_open = False

    def __init__(self):
        self.asked = 0

    def on_started_again(self, callback):
        self.start_again = callback

    def show_the_open_one(self):
        self.asked += 1


@pytest.fixture
def windows(qapp, monkeypatch):
    monkeypatch.setattr(app_module, "_CLOSE_HINT_DELAY_MS", 1)
    window, app, tray, running = MainWindow(), _App(), _Tray(), _Running()
    app_module._wire_windows_window(app, window, tray, running)
    yield window, app, tray, running
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


async def test_starting_the_app_again_opens_the_closed_window(windows, qtbot):
    window, app, tray, running = windows
    window.show()
    window.close()
    qtbot.waitUntil(lambda: tray.explained == 1)
    running.start_again()
    assert window.isVisible()
    window.showMinimized()
    running.start_again()
    assert not window.isMinimized()

    window.close()
    app.closing = True
    running.start_again()
    assert not window.isVisible()
    qtbot.wait(30)
    assert tray.explained == 1  # said once


@pytest.fixture
def already_open(monkeypatch):
    """A copy of the app is open: it says how often it was asked for its window."""
    running = _Running()
    running.already_open = True
    monkeypatch.setattr(windows_instance, "running_app", lambda: running)
    return running


def test_a_second_start_ends_before_it_touches_the_log(already_open, monkeypatch):
    monkeypatch.setattr(app_module, "_configure_logging", lambda: pytest.fail("log opened"))
    monkeypatch.setattr(app_module.former_name, "move_data_folder", lambda: pytest.fail("moved"))
    monkeypatch.setattr(sys, "argv", ["roomkit-assistant"])
    app_module.main()
    assert already_open.asked == 1


def test_a_second_start_of_the_built_app_ends_before_the_imports(already_open, monkeypatch):
    started = []
    monkeypatch.setattr(app_module, "main", lambda: started.append(True))
    monkeypatch.setattr(sys, "argv", ["roomkit assistant.exe"])
    runpy.run_module("roomkit_assistant", run_name="__main__")
    assert already_open.asked == 1 and not started

    monkeypatch.setattr(sys, "argv", ["roomkit assistant.exe", "--doctor"])
    runpy.run_module("roomkit_assistant", run_name="__main__")
    assert already_open.asked == 1 and started


def test_the_check_loads_no_qt():
    # PySide6 reads its graphics environment as it loads, and app sets it before.
    code = "import sys, roomkit_assistant.windows_instance; sys.exit('PySide6' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


@pytest.mark.parametrize(("platform", "how"), [("darwin", "⌘Q"), ("win32", "Right-click")])
def test_the_first_close_says_how_to_quit(qapp, monkeypatch, platform, how):
    said = []
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    service = TrayService()
    monkeypatch.setattr(service, "_notify", lambda title, detail, opens: said.append(detail))
    monkeypatch.setattr(sys, "platform", platform)
    service.on_window_closed()
    assert how in said[0]


@pytest.fixture
def about(qapp, qtbot, monkeypatch):
    """The About page in a dialog, as Settings shows it on Windows."""
    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", "win32")
        page = about_page._AboutPage({})
    dialog = QDialog()
    QVBoxLayout(dialog).addWidget(page)
    qtbot.addWidget(dialog)
    dialog.show()
    return page, dialog


def test_quit_closes_settings_then_the_app(about, qtbot, monkeypatch):
    page, dialog = about
    order = []
    dialog.accepted.connect(lambda: order.append("saved"))
    monkeypatch.setattr(about_page, "quit_app", lambda: order.append("quit"))
    page.quit_button.click()
    qtbot.waitUntil(lambda: order == ["saved", "quit"])


def test_quit_waits_for_a_running_install_and_says_so(about, monkeypatch):
    page, dialog = about
    asked = []
    monkeypatch.setattr(about_page, "installer", lambda: type("Busy", (), {"busy": True}))
    monkeypatch.setattr(about_page, "quit_app", lambda: asked.append(True))
    page.quit_button.click()
    assert asked and dialog.isVisible()
    assert page.feedback.text() == about_page.QUIT_WAITS


_TWO_STARTS = """
import sys
from PySide6.QtCore import QCoreApplication, QTimer
from roomkit_assistant.windows_instance import RunningApp

running = RunningApp()
if running.already_open:
    running.show_the_open_one()
    print("already open")
    sys.exit()
app = QCoreApplication([])
if sys.argv[1:] == ["alone"]:
    print("alone")
    sys.exit()
running.on_started_again(lambda: (print("started again", flush=True), app.quit()))
QTimer.singleShot(20000, app.quit)
print("first", flush=True)
app.exec()
running.release()
print(input(), flush=True)
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows events")
def test_two_real_starts_meet(tmp_path):
    def start(*args):
        return subprocess.Popen(
            [sys.executable, "-c", _TWO_STARTS, *args],
            env={**os.environ, "USERPROFILE": str(tmp_path)},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    first = start()
    try:
        assert first.stdout.readline().strip() == "first"
        assert start("alone").communicate(timeout=30)[0].strip() == "already open"
        assert first.stdout.readline().strip() == "started again"
        # It let go of the event while it closes: the next start is a new app.
        assert start("alone").communicate(timeout=30)[0].strip() == "alone"
        assert first.communicate("closed\n", timeout=30)[0].strip() == "closed"
    finally:
        first.kill()
