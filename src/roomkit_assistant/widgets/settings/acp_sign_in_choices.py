"""The ways to sign in that a coding agent offers, in its project's dialog."""

from __future__ import annotations

import shlex
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from roomkit_assistant.acp_projects import ACPProject
from roomkit_assistant.acp_sign_in import SignInMethod, open_terminal
from roomkit_assistant.terminal_launch import TerminalRun
from roomkit_assistant.widgets.settings.controls import label


def _explanation(project: ACPProject, method: SignInMethod) -> str:
    """What the button does. The user sees what the agent adds to its own command."""
    parts = [method.description.strip().rstrip(".")]
    if method.args is not None:
        program, *args = project.command()
        env = [f"{name}={value}" for name, value in method.env.items()]
        command = shlex.join([*env, Path(program).name, *args, *method.args])
        parts.append(f"Opens a terminal with: {command}")
    return ". ".join(filter(None, parts))


class SignInChoices(QWidget):
    """A button per method, and the wait for the one that runs in a terminal."""

    chosen = Signal(str)  # A method the agent runs itself, by its ID.
    terminal_opened = Signal()
    terminal_failed = Signal(str)
    signed_in = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.buttons: list[QPushButton] = []
        self._run: TerminalRun | None = None
        self._watch = QTimer(self)
        self._watch.setInterval(500)
        self._watch.timeout.connect(self._check)
        self.hide()

    def offer(self, project: ACPProject, methods: tuple[SignInMethod, ...]) -> None:
        self.clear()
        for method in methods:
            button = QPushButton(method.name.replace("&", "&&"))
            button.setAutoDefault(False)
            button.clicked.connect(partial(self._start, project, method))
            self._layout.addWidget(button)
            self.buttons.append(button)
            if text := _explanation(project, method):
                hint = label(text, "settingsHint")
                hint.setTextFormat(Qt.PlainText)
                self._layout.addWidget(hint)
        self.setVisible(bool(methods))

    def clear(self) -> None:
        """Withdraw the choices. A terminal already open is no longer waited for."""
        self._stop_waiting()
        self.buttons.clear()
        while item := self._layout.takeAt(0):
            if widget := item.widget():
                widget.hide()
                widget.deleteLater()
        self.hide()

    def _start(self, project: ACPProject, method: SignInMethod) -> None:
        self._stop_waiting()
        if method.args is None:
            self.chosen.emit(method.id)
            return
        try:
            self._run = open_terminal(project, method)
        except (OSError, ValueError) as exc:
            self.terminal_failed.emit(f"Could not open a terminal. {exc}")
            return
        self._watch.start()
        self.terminal_opened.emit()

    def _stop_waiting(self) -> None:
        self._watch.stop()
        if self._run is not None:
            self._run.discard()
            self._run = None

    def _check(self) -> None:
        code = self._run.exit_code() if self._run is not None else None
        if code is None:
            return
        self._stop_waiting()
        if code == 0:
            self.signed_in.emit()
        else:
            self.terminal_failed.emit("Sign-in did not finish. Choose a way to try again.")
