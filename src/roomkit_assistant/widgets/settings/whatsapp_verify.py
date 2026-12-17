"""Local confirmation of the human owner of a linked WhatsApp account."""

from __future__ import annotations

import asyncio

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant import whatsapp_chat
from roomkit_assistant.whatsapp_access import Access, OwnerCheck
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.widgets.settings.controls import FeedbackLabel


class VerifyOwner(QDialog):
    def __init__(self, parent: QWidget, account: str, target: str, slot: Slot) -> None:
        super().__init__(parent)
        self.slot = slot
        self.setWindowTitle("Verify your personal WhatsApp")
        self._account = account
        self._target = target
        self.result_access: tuple[Access, str] | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)
        self.instructions = QLabel()
        self.instructions.setTextFormat(Qt.PlainText)
        self.instructions.setWordWrap(True)
        self.instructions.setFixedWidth(400)
        layout.addWidget(self.instructions)
        code_row = QHBoxLayout()
        self.code = QLabel()
        self.code.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.code.setAlignment(Qt.AlignCenter)
        self.code.setStyleSheet("font-size: 26px; font-weight: 600; padding: 5px 0;")
        code_row.addWidget(self.code, 1)
        self.copy = QPushButton("Copy code")
        self.copy.setAutoDefault(False)
        self.copy.clicked.connect(self._copy)
        code_row.addWidget(self.copy)
        layout.addLayout(code_row)
        self.status = FeedbackLabel()
        self.status.setFixedWidth(400)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.rejected.connect(self.reject)
        self.retry = buttons.addButton("New code", QDialogButtonBox.ActionRole)
        self.retry.setAutoDefault(False)
        self.retry.clicked.connect(self._begin)
        self.confirm = buttons.addButton("Confirm owner", QDialogButtonBox.AcceptRole)
        self.confirm.setAutoDefault(False)
        self.confirm.clicked.connect(self._confirm)
        buttons.button(QDialogButtonBox.Cancel).setDefault(True)
        layout.addWidget(buttons)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._update)
        self.finished.connect(self._finish)
        self._begin()

    def _begin(self) -> None:
        self.check = OwnerCheck(self._account)
        self.instructions.setText(
            f"From your personal WhatsApp, send these six digits privately to the "
            f"assistant account {self._target}. Spaces are optional."
        )
        self.code.setText("Connecting…")
        self.code.show()
        self.copy.setText("Copy code")
        self.copy.setEnabled(False)
        self.copy.show()
        self.retry.hide()
        self.confirm.setEnabled(False)
        self.confirm.hide()
        self.status.set_status("Wait for the code. Verification does not link a new device.")
        self.task = asyncio.ensure_future(self._listen())
        self.timer.start(250)
        self.adjustSize()

    def _copy(self) -> None:
        if self.check.ready and self.check.code and not self.check.expired:
            QApplication.clipboard().setText(self.check.code)
            self.copy.setText("Copied")

    def _finish(self) -> None:
        self.timer.stop()
        self.check.code = ""
        self.check.sender = None
        self.check.expires = 0
        if not self.task.done():
            self.task.cancel()

    def _failed(self, reason: str) -> None:
        self.timer.stop()
        self.check.code = ""
        self.check.sender = None
        self.code.clear()
        self.code.hide()
        self.copy.hide()
        self.confirm.setEnabled(False)
        self.confirm.hide()
        self.instructions.setText("Verify your personal number")
        self.status.set_status(reason, "error")
        self.retry.show()
        self.adjustSize()

    def _update(self) -> None:
        if self.check.expired:
            self.copy.setEnabled(False)
            self.code.clear()
            if self.task.done():
                self._failed(
                    "Five incorrect attempts. Request a new code."
                    if not self.check.attempts_left
                    else "This code expired. Request a new code."
                )
        elif self.check.ready and self.check.code:
            code = self.check.code
            self.code.setText(f"{code[:3]} {code[3:]}")
            self.copy.setEnabled(True)
            minutes, seconds = divmod(self.check.seconds_left, 60)
            status = f"Waiting for your message  ·  {minutes}:{seconds:02d} left"
            if self.status.text() != status:
                self.status.set_status(status)

    async def _listen(self) -> None:
        try:
            await whatsapp_chat.chat_service().for_slot(self.slot).verify_owner(self.check)
        except TimeoutError:
            if isValid(self):
                self._failed("This code expired. Request a new code.")
            return
        except Exception:
            if isValid(self):
                self._failed("Could not verify. Check the link and try again.")
            return
        if isValid(self) and not self.check.expired and (sender := self.check.sender):
            self.instructions.setText(
                f"Did you send the code to {self._target} from this account?"
            )
            self.copy.hide()
            self.code.setText(sender.label)
            self.status.set_status(
                "This personal number will be the owner. The assistant stays linked."
                if sender.number
                else "WhatsApp hid your number. Groups can recognize you. Alerts are unavailable."
            )
            self.confirm.setEnabled(True)
            self.confirm.show()
            self.adjustSize()

    def _confirm(self) -> None:
        sender = self.check.sender
        try:
            self.result_access = self.check.confirm(self.slot.device())
        except ValueError:
            self._failed("Check the account and start verification again.")
            return
        access, _ = self.result_access
        if sender and access.owner and not sender.number:
            service = whatsapp_chat.chat_service().for_slot(self.slot)
            service.welcomes.stage(access.chat_grant, access.owner, sender)
        self.accept()
