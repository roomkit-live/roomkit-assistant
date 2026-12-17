"""Local account role and explicit confirmation of the separate human owner."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import whatsapp_access
from roomkit_assistant.whatsapp_access import Access, OwnerChat, account_key
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.widgets.settings.controls import (
    SettingRow,
    SettingsToggle,
    label,
)
from roomkit_assistant.widgets.settings.whatsapp_owner import OwnerChatSettings
from roomkit_assistant.widgets.settings.whatsapp_verify import VerifyOwner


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
        self.dialog: VerifyOwner | None = None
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
                "Changing the role or owner resets replies and alert permissions.",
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
        self.private_chat = OwnerChatSettings(
            slot, OwnerChat.read(settings.get(whatsapp_access.OWNER_CHAT), self.access)
        )
        layout.addWidget(self.private_chat)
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
        self.private_chat.reset()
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
        self.private_chat.setVisible(role == "assistant")
        self.private_chat.refresh(bool(owner and self._account))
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
            self.hint.setText("Private replies, “Only me” and alerts use this number.")
        elif owner:
            self.owner.setText(f"Your verified WhatsApp ID  ·  ••••{owner.suffix}")
            self.hint.setText("Chats can recognize your ID. Alerts require a verified number.")
        else:
            self.owner.setText("Your personal number  ·  Unverified")
            self.hint.setText("Verify by private message to enable private or group replies.")

    def _verify(self) -> None:
        if self.dialog or not self._account:
            return
        dialog = VerifyOwner(self, self._account, self._target, self.slot)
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
            whatsapp_access.OWNER_CHAT: self.private_chat.serialize(self.access),
            whatsapp_access.ALERTS: self.alerts.isChecked()
            and bool(self.access and self.access.owner),
        }
