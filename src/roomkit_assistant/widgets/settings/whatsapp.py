"""WhatsApp pairing progress and account-specific permission for private replies."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import phone_tools, whatsapp_chat
from roomkit_assistant.widgets.settings.controls import FeedbackLabel, SettingRow, SettingsToggle


class WhatsAppSelfChat(QWidget):
    """Grant automatic replies only to the account shown when switched on."""

    def __init__(self, settings: dict) -> None:
        super().__init__()
        self.grant = settings.get(whatsapp_chat.SETTING, "")
        self._account = ""
        self._reason = ""
        title = "Chat with Assistant on WhatsApp"
        self.toggle = SettingsToggle(title, bool(self.grant))
        self.toggle.setObjectName(whatsapp_chat.SETTING)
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
        service = whatsapp_chat.chat_service()
        text = self._reason
        if not text and self.grant:
            text = service.status or "Close Settings to start self-chat."
        elif not self.grant and service.connected:
            text = "Close Settings to stop self-chat."
        if text != self.status.text():
            self.status.set_status(text)
        if self.grant and not self._reason and not self._timer.isActive():
            self._timer.start(1000)
        elif not self.grant or self._reason:
            self._timer.stop()


class WhatsAppLink(QWidget):
    refreshed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.button = QPushButton("Link with QR code…")
        self.button.setObjectName("phone_whatsapp_link")
        self.button.clicked.connect(self._link)
        self.status = FeedbackLabel()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 12)
        layout.addWidget(
            SettingRow(
                "WhatsApp Personal",
                "Experimental, unofficial client. WhatsApp may suspend the account. "
                "Use a test account and contact only people who consent. "
                "Remove this device in WhatsApp → Linked devices.",
                self.button,
            )
        )
        self.status.setContentsMargins(20, 0, 20, 0)
        layout.addWidget(self.status)
        self._dialog: QDialog | None = None

    def refresh(self) -> None:
        try:
            device = phone_tools.whatsapp_device()
        except phone_tools.PhoneSetupError as exc:
            self.refreshed.emit(None)
            self.status.set_status(str(exc), "error")
            self.button.setEnabled(False)
            return
        self.refreshed.emit(device)
        if whatsapp_chat.chat_service().connected:
            self.button.setText("Connected")
            self.button.setEnabled(False)
            self.status.set_status(
                f"{device.label} · Turn off self-chat and close Settings to check the link."
            )
            return
        self.button.setEnabled(True)
        self.button.setText("Check link…" if device.label else "Link with QR code…")
        self.status.set_status(
            f"Saved device · {device.label}" if device.label else "No linked device saved."
        )

    def _link(self) -> None:
        if self._dialog:
            return
        try:
            pairing = phone_tools.whatsapp_device().pair()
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
        instructions = QLabel(
            "On your phone, open WhatsApp → Linked devices → Link a device.\n"
            "Scan this code privately. Linking saves this device immediately."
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

        def finish() -> None:
            timer.stop()
            qr.clear()
            pairing.close()
            self._dialog = None
            self.refresh()
            if failure:
                self.status.set_status(failure, "error")
            dialog.deleteLater()

        def update() -> None:
            nonlocal failure
            try:
                state = pairing.poll()
                if state == "linked":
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
