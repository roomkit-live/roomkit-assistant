"""WhatsApp account linking, removal and permission for private replies."""

from __future__ import annotations

import asyncio

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant import phone_tools, whatsapp_chat
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.widgets.settings.controls import FeedbackLabel, SettingRow, SettingsToggle


class WhatsAppSelfChat(QWidget):
    """Grant automatic replies only to the account shown when switched on."""

    def __init__(self, settings: dict, slot: Slot = Slot.PRIMARY) -> None:
        super().__init__()
        self.slot = slot
        self.grant = settings.get(whatsapp_chat.SETTING, "")
        self._account = ""
        self._reason = ""
        title = "Chat with Assistant on WhatsApp"
        self.toggle = SettingsToggle(title, bool(self.grant))
        self.toggle.setObjectName(slot.key(whatsapp_chat.SETTING))
        self.toggle.toggled.connect(self._toggled)
        self.status = FeedbackLabel()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(
            SettingRow(
                title,
                "Automatically reply to every new text in Message yourself from your phone or "
                "another linked device. Uses your Text chat model while Assistant is open. "
                "If Search the web is enabled in Tools, queries go to your search service. "
                "No desktop tools, contacts or groups.",
                self.toggle,
            )
        )
        self.status.setContentsMargins(20, 0, 20, 12)
        layout.addWidget(self.status)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._status)

    def refresh(self, device: object) -> None:
        self._account = whatsapp_chat.account_key(device)
        self._reason = ""
        if not self._account:
            self._reason = "Link a WhatsApp account above to use self-chat."
        elif whatsapp_chat.source_type() is None:
            self._reason = whatsapp_chat.UPDATE
        if self.grant and self._account and self.grant != self._account:
            self.toggle.setChecked(False)
        self.toggle.setEnabled(not self._reason or bool(self.grant))
        self._status()

    def _toggled(self, checked: bool) -> None:
        self.grant = self._account if checked else ""
        self.toggle.setEnabled(not self._reason or checked)
        self._status()

    def _status(self) -> None:
        service = whatsapp_chat.chat_service().for_slot(self.slot)
        text = self._reason
        if not text and self.grant:
            text = service.status or "Close Settings to start self-chat."
        elif not self.grant and service.listening_to_self:
            text = "Close Settings to stop self-chat."
        if text != self.status.text():
            self.status.set_status(text)
        if self.grant and not self._reason and not self._timer.isActive():
            self._timer.start(1000)
        elif not self.grant or self._reason:
            self._timer.stop()


class _UnlinkDialog(QDialog):
    def __init__(self, parent: QWidget, account: str, label: str, slot: Slot) -> None:
        super().__init__(parent)
        self.slot = slot
        self.setWindowTitle("Unlink WhatsApp")
        self._account = account
        self._task: asyncio.Task[None] | None = None
        self.local_only = False
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(16)
        warning = QLabel(
            f"Unlink {label} from Assistant?\n\n"
            "This removes this device, group profiles and permissions for this number. "
            "Other linked accounts keep their settings."
        )
        warning.setWordWrap(True)
        warning.setFixedWidth(400)
        warning.setMinimumHeight(warning.heightForWidth(warning.width()))
        layout.addWidget(warning)
        self.status = FeedbackLabel()
        self.status.setFixedWidth(warning.width())
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.buttons.rejected.connect(self.reject)
        self.confirm = self.buttons.addButton(
            "Unlink", QDialogButtonBox.ButtonRole.DestructiveRole
        )
        self.confirm.clicked.connect(lambda: self._start(False))
        self.local = self.buttons.addButton(
            "Remove locally", QDialogButtonBox.ButtonRole.ActionRole
        )
        self.local.hide()
        self.local.clicked.connect(lambda: self._start(True))
        layout.addWidget(self.buttons)
        # Opening the confirmation with Return must not also confirm removal.
        for action in (self.confirm, self.local):
            action.setAutoDefault(False)
            action.setDefault(False)
        cancel = self.buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel.setDefault(True)
        cancel.setFocus()

    def reject(self) -> None:
        if self._task is None:
            super().reject()

    def _start(self, local_only: bool) -> None:
        if self._task is not None:
            return
        self.buttons.setEnabled(False)
        self.status.set_status("Removing local link…" if local_only else "Unlinking WhatsApp…")
        self.status.setMinimumHeight(self.status.heightForWidth(self.status.width()))
        self._task = asyncio.ensure_future(self._unlink(local_only))

    async def _unlink(self, local_only: bool) -> None:
        offer_local = False
        try:
            await (
                whatsapp_chat.chat_service()
                .for_slot(self.slot)
                .unlink(self._account, local_only=local_only)
            )
        except phone_tools.PhoneSetupError as exc:
            error = str(exc)
        except BlockingIOError:
            error = (
                "Finish any WhatsApp call, send or lookup and close other sessions, then retry."
            )
        except (RuntimeError, TimeoutError):
            offer_local = not local_only
            error = (
                "Could not confirm removal. Retry, or choose Remove locally to forget the link "
                "on this computer only. Then remove Assistant in WhatsApp → Linked devices."
                if offer_local
                else "Could not clear the local link. Check the device and retry."
            )
        except Exception:
            error = "Could not access the saved WhatsApp device. Check the link and retry."
        else:
            self.local_only = local_only
            if isValid(self):
                self.accept()
            return
        finally:
            self._task = None
        if isValid(self):
            self.status.set_status(error, "error")
            self.local.setVisible(offer_local)
            self.buttons.setEnabled(True)
            self.status.setMinimumHeight(self.status.heightForWidth(self.status.width()))


class WhatsAppLink(QWidget):
    refreshed = Signal(object)
    unlinked = Signal()
    new_link = Signal(str)
    cancelled = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.slot = Slot.PRIMARY
        self.suggested_role = ""
        self.button = QPushButton("Link with QR code…")
        self.button.setObjectName("phone_whatsapp_link")
        self.button.clicked.connect(self._link)
        self.unlink_button = QPushButton("Unlink…")
        self.unlink_button.setObjectName("phone_whatsapp_unlink")
        self.unlink_button.clicked.connect(self._unlink)
        self.unlink_button.hide()
        self._account = ""
        self._label = ""
        self.status = FeedbackLabel()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 12)
        layout.addWidget(
            SettingRow(
                "WhatsApp connection",
                "This unofficial client risks account suspension. "
                "Use a test account and get consent before messaging.",
                self.button,
            )
        )
        footer = QHBoxLayout()
        footer.setContentsMargins(20, 0, 20, 0)
        footer.addWidget(self.status, 1)
        footer.addWidget(self.unlink_button)
        layout.addLayout(footer)
        self._dialog: QDialog | None = None

    @property
    def linked(self) -> bool:
        return bool(self._account)

    def refresh(self) -> None:
        try:
            device = self.slot.device()
        except phone_tools.PhoneSetupError as exc:
            self._account = self._label = ""
            self.unlink_button.hide()
            self.refreshed.emit(None)
            self.status.set_status(str(exc), "error")
            self.button.setEnabled(False)
            return
        self._account = whatsapp_chat.account_key(device)
        self._label = device.label or ""
        self.unlink_button.setVisible(bool(self._account))
        self.refreshed.emit(device)
        if self._account and whatsapp_chat.chat_service().for_slot(self.slot).connected:
            self.button.setText("Connected")
            self.button.setEnabled(False)
            self.status.set_status(f"Linked by QR · {device.label}")
            return
        self.button.setEnabled(True)
        self.button.setText("Check link…" if device.label else "Link with QR code…")
        self.status.set_status(
            f"Linked by QR · {device.label}" if device.label else "No linked device saved."
        )

    def _unlink(self) -> None:
        if self._dialog or not self._account:
            return
        dialog = _UnlinkDialog(self, self._account, self._label, self.slot)
        self._dialog = dialog

        def finish(result: int) -> None:
            self._dialog = None
            if result == QDialog.DialogCode.Accepted:
                self.unlinked.emit()
                self.refresh()
                self.status.set_status(
                    "Local link removed. Check WhatsApp → Linked devices on your phone."
                    if dialog.local_only
                    else "Account unlinked. Scan a new QR code to switch accounts."
                )
            else:
                self.refresh()
            dialog.deleteLater()

        dialog.finished.connect(finish)
        dialog.open()

    def _link(self) -> None:
        if self._dialog:
            return
        try:
            pairing = self.slot.device().pair()
        except (phone_tools.PhoneSetupError, OSError, RuntimeError):
            self.status.set_status(
                "Cannot open the device. Wait for active calls or sends to finish and retry.",
                "error",
            )
            return
        dialog = QDialog(self)
        self._dialog = dialog
        dialog.setWindowTitle("Link WhatsApp")
        layout = QVBoxLayout(dialog)
        prompt = {
            "personal": "Scan with your personal WhatsApp. Your assistant stays linked.",
            "assistant": "Scan with the assistant’s WhatsApp. Your personal account stays linked.",
        }.get(
            self.suggested_role, "Scan with the phone you want to link. You can add another later."
        )
        instructions = QLabel(
            prompt + "\n\nOpen WhatsApp → Linked devices → Link a device. "
            "Scan privately. Linking takes effect immediately."
        )
        instructions.setWordWrap(True)
        layout.addWidget(instructions)
        qr = QLabel("Connecting…")
        qr.setObjectName("phone_whatsapp_qr")
        qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        qr.setMinimumSize(400, 400)
        layout.addWidget(qr)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        timer = QTimer(dialog)
        failure = ""

        def finish(result: int) -> None:
            timer.stop()
            qr.clear()
            pairing.close()
            self._dialog = None
            self.refresh()
            if failure:
                self.status.set_status(failure, "error")
            elif result == QDialog.Rejected and not self.linked:
                self.cancelled.emit()
            dialog.deleteLater()

        def update() -> None:
            nonlocal failure
            try:
                state = pairing.poll()
                if state == "linked":
                    account = whatsapp_chat.account_key(self.slot.device())
                    if self._account != account:
                        self.new_link.emit(account)
                    dialog.accept()
                    return
                if state in ("connecting", "saving"):
                    qr.setText("Connecting…" if state == "connecting" else "Saving device…")
                    return
                if state == "qr":
                    data = pairing.qr_png()
                    pixmap = QPixmap()
                    if data and pixmap.loadFromData(data, "PNG"):
                        qr.setPixmap(pixmap)
                    else:
                        qr.setText("Refreshing code…")
                    return
            except (ValueError, OSError, RuntimeError):
                state = "failed"
            failure = {
                "locked": "WhatsApp has restricted this account. Check WhatsApp on your phone.",
                "replaced": "This link is active elsewhere. Close the other session and retry.",
                "unlinked": "WhatsApp removed this device. Link again to get a new QR code.",
            }.get(state, "Could not link WhatsApp. Check your connection and retry.")
            dialog.reject()

        dialog.finished.connect(finish)
        timer.timeout.connect(update)
        timer.start(500)
        dialog.open()
