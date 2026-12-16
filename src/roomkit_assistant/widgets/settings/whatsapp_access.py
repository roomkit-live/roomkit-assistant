"""Local account role and explicit confirmation of the separate human owner."""

from __future__ import annotations

import asyncio

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant import whatsapp_access, whatsapp_chat
from roomkit_assistant.whatsapp_access import Access, OwnerCheck, account_key
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingRow,
    SettingsToggle,
    label,
)


class _VerifyOwner(QDialog):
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
        try:
            self.result_access = self.check.confirm(self.slot.device())
        except ValueError:
            self._failed("Check the account and start verification again.")
            return
        self.accept()


class WhatsAppAccess(QWidget):
    changed = Signal()

    def __init__(self, settings: dict, slot: Slot = Slot.PRIMARY) -> None:
        super().__init__()
        self.slot = slot
        self.raw = settings.get(whatsapp_access.SETTING, "")
        self.access = Access.read(self.raw)
        self.number = settings.get(whatsapp_access.NUMBER, "")
        self._account = ""
        self._target = ""
        self.dialog: _VerifyOwner | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.role = QComboBox()
        self.role.setProperty("settingsFormField", True)
        self.role.setAccessibleName("WhatsApp account role")
        self.role.addItem("Choose a role…", "")
        self.role.addItem("My personal account", "personal")
        self.role.addItem("Dedicated assistant", "assistant")
        layout.addWidget(
            SettingRow(
                "Who sends replies?",
                "Changing the role or owner resets group and alert permissions.",
                self.role,
            )
        )
        self.details = QWidget()
        details = QVBoxLayout(self.details)
        details.setContentsMargins(20, 0, 20, 12)
        row = QHBoxLayout()
        identities = QVBoxLayout()
        identities.setSpacing(4)
        self.assistant = label("", "settingsRowTitle")
        self.owner = label("", "settingsRowTitle")
        self.hint = label("", "settingsHint")
        for item in (self.assistant, self.owner, self.hint):
            item.setTextFormat(Qt.PlainText)
            identities.addWidget(item)
        row.addLayout(identities, 1)
        self.verify = QPushButton("Verify my number…")
        self.verify.clicked.connect(self._verify)
        row.addWidget(self.verify)
        self.remove = QPushButton("Remove owner")
        self.remove.clicked.connect(self._remove)
        row.addWidget(self.remove)
        details.addLayout(row)
        layout.addWidget(self.details)
        self.alerts = SettingsToggle(
            "Alerts to verified owner", settings.get(whatsapp_access.ALERTS) is True
        )
        self.alerts_row = SettingRow(
            "Alerts to verified owner",
            "Choose WhatsApp for each automation to get alerts on your personal phone.",
            self.alerts,
        )
        layout.addWidget(self.alerts_row)
        self._show_role()
        self.role.currentIndexChanged.connect(self._choose)

    @property
    def personal(self) -> bool:
        return self.raw == "" or bool(self.access and self.access.role == "personal")

    def refresh(self, device: object) -> None:
        self._account = account_key(device)
        self._target = "••••" + getattr(device, "account", "")[-4:] if self._account else ""
        if self.access and self._account and self.access.account != self._account:
            self.reset()
        else:
            self._show_role()

    def restrict_role(self, peer_role: str, duplicate: bool) -> None:
        for index in (1, 2):
            self.role.model().item(index).setEnabled(self.role.itemData(index) != peer_role)
        if duplicate or (
            peer_role and self.role.currentData() and self.role.currentData() != peer_role
        ):
            self.role.setEnabled(False)

    def assign(self, account: str, role: str) -> None:
        if account and role in ("personal", "assistant"):
            self._set(
                Access(account=account, role="personal" if role == "personal" else "assistant")
            )
        else:
            self.reset()

    def reset(self) -> None:
        self._set(None)

    def _set(self, access: Access | None, number: str = "") -> None:
        self.access = access
        self.raw = access.model_dump_json() if access else whatsapp_access.UNASSIGNED
        self.number = number
        self.alerts.setChecked(False)
        self._show_role()
        self.changed.emit()

    def _choose(self) -> None:
        role = self.role.currentData()
        if self._account and role:
            self._set(Access(account=self._account, role=role))
        else:
            self.reset()

    def _remove(self) -> None:
        self._set(Access(account=self._account, role="assistant"))

    def _show_role(self) -> None:
        access = self.access
        role = access.role if access else "personal" if self.personal else ""
        with QSignalBlocker(self.role):
            self.role.setCurrentIndex(self.role.findData(role))
        self.role.setEnabled(bool(self._account))
        self.details.setVisible(role == "assistant")
        self.alerts_row.setVisible(role == "assistant")
        owner = access.owner if access else None
        self.verify.setVisible(not owner)
        self.verify.setEnabled(bool(self._account))
        self.remove.setVisible(bool(owner))
        self.remove.setEnabled(bool(self._account))
        self.alerts.setEnabled(bool(owner and owner.phone and self.number and self._account))
        self.assistant.setText(
            f"Assistant account  ·  {self._target}" if self._target else "Check the linked account"
        )
        if owner and owner.phone and self.number:
            self.owner.setText(f"Your personal number  ·  ••••{owner.suffix}  ·  Verified")
            self.hint.setText("“Only me” and approved alerts use your verified number.")
        elif owner:
            self.owner.setText(f"Your verified WhatsApp ID  ·  ••••{owner.suffix}")
            self.hint.setText("Groups can recognize your ID. Alerts require a verified number.")
        else:
            self.owner.setText("Your personal number  ·  Unverified")
            self.hint.setText("Verify by private message to enable group replies.")

    def _verify(self) -> None:
        if self.dialog or not self._account:
            return
        dialog = _VerifyOwner(self, self._account, self._target, self.slot)
        self.dialog = dialog

        def finish(result: int) -> None:
            self.dialog = None
            if result == QDialog.Accepted and dialog.result_access:
                self._set(*dialog.result_access)
            dialog.deleteLater()

        dialog.finished.connect(finish)
        dialog.open()

    def get_settings(self) -> dict:
        return {
            whatsapp_access.SETTING: self.raw,
            whatsapp_access.NUMBER: self.number,
            whatsapp_access.ALERTS: self.alerts.isChecked()
            and bool(self.access and self.access.owner),
        }
