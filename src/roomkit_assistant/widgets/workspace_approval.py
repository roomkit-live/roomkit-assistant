"""Non-blocking, per-call review of connected account actions."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant.widgets.dialogs import open_dialog
from roomkit_assistant.workspace_client import Approval


def show_approval(parent: QWidget, request: Approval) -> QDialog:
    dialog = QDialog(parent)
    dialog.setWindowTitle(f"{request.provider} {request.service} · {request.tool}")
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    layout = QVBoxLayout(dialog)
    # The message can contain external recipients, user data, links or HTML.
    # Display the literal contents with no link activation or remote resources.
    details = QPlainTextEdit()
    details.setReadOnly(True)
    details.setPlainText(request.message)
    layout.addWidget(details)
    question = QLabel()
    question.setTextFormat(Qt.PlainText)
    question.setText(request.title)
    question.setWordWrap(True)
    layout.addWidget(question)
    actions = QHBoxLayout()
    layout.addLayout(actions)

    def choose(value: str) -> None:
        request.answer(value)
        dialog.accept()

    deny = QPushButton(request.choices["DENY_ONCE"])
    deny.setDefault(True)
    deny.clicked.connect(lambda: choose("DENY_ONCE"))
    actions.addWidget(deny)
    actions.addStretch()
    more = QMenu(dialog)
    for value, title in request.choices.items():
        if value not in ("DENY_ONCE", "ALLOW_ONCE"):
            action = more.addAction(title.replace("&", "&&"))
            action.triggered.connect(lambda checked=False, v=value: choose(v))
    if not more.isEmpty():
        persistent = QPushButton("Always allow…")
        persistent.setAutoDefault(False)
        persistent.setMenu(more)
        actions.addWidget(persistent)
    if "ALLOW_ONCE" in request.choices:
        once = QPushButton(request.choices["ALLOW_ONCE"])
        once.setAutoDefault(False)
        once.clicked.connect(lambda: choose("ALLOW_ONCE"))
        actions.addWidget(once)
    dialog.finished.connect(lambda: request.answer(None))
    dialog.destroyed.connect(lambda: request.answer(None))
    request.future.add_done_callback(lambda _: dialog.reject() if isValid(dialog) else None)
    dialog.resize(520, 330)
    open_dialog(dialog)
    deny.setFocus()
    return dialog
