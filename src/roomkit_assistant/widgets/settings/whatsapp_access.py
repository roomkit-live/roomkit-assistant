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
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant import (
    whatsapp_access,
    whatsapp_calls,
    whatsapp_chat,
    whatsapp_media,
    whatsapp_voice,
)
from roomkit_assistant.whatsapp_access import Access, OwnerChat, OwnerCheck, account_key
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


class _OwnerChatSettings(QWidget):
    """Keep the private chat opt-in separate from alerts and group permissions."""

    def __init__(self, slot: Slot, chat: OwnerChat | None) -> None:
        super().__init__()
        self.slot = slot
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        title = "Reply to my private messages"
        self.toggle = SettingsToggle(title, chat is not None)
        self.toggle.setObjectName(slot.key(whatsapp_access.OWNER_CHAT))
        layout.addWidget(
            SettingRow(
                title,
                "When you turn this on and close Settings, the assistant sends you a private "
                "welcome, then replies using your Text chat model.",
                self.toggle,
            )
        )
        self.status = FeedbackLabel()
        self.status.setContentsMargins(20, 0, 20, 10)
        layout.addWidget(self.status)
        self.options = QWidget()
        rows = QVBoxLayout(self.options)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        self.name = QLineEdit()
        self.name.setMaxLength(40)
        self.name.setPlaceholderText("Assistant")
        self.name.setFixedWidth(180)
        if chat:
            self.name.setText(chat.name)
        rows.addWidget(
            SettingRow(
                "Private chat name",
                "You can start a conversation without typing this name.",
                self.name,
            )
        )
        self.typing = SettingsToggle("Typing indicator", chat.typing if chat else True)
        rows.addWidget(
            SettingRow(
                "Typing indicator",
                "Show when the assistant is typing or recording a reply.",
                self.typing,
            )
        )
        source = whatsapp_chat.source_type()
        reaction_supported = callable(getattr(source, "react_to_private", None))
        self.thinking_reaction = SettingsToggle(
            "Thinking reaction", chat.thinking_reaction if chat else True
        )
        self.thinking_reaction.setEnabled(reaction_supported)
        rows.addWidget(
            SettingRow(
                "Thinking reaction",
                "Show 👀 on your message after 5 seconds. Remove it after the reply."
                if reaction_supported
                else "Update roomkit-providers for the temporary 👀 reaction.",
                self.thinking_reaction,
            )
        )
        supported = whatsapp_chat.supports_private_media(source)
        if not supported:
            update = FeedbackLabel()
            update.setContentsMargins(20, 8, 20, 8)
            rows.addWidget(update)
            update.set_status(whatsapp_media.UPDATE)
        self.photos = SettingsToggle("Photos", chat.photos if chat else False)
        self.photos.setEnabled(supported)
        rows.addWidget(
            SettingRow(
                "Photos",
                "The Text chat vision model can see up to 2 recent photos for follow-ups.",
                self.photos,
            )
        )
        self.voice_notes = SettingsToggle("Voice notes", chat.voice_notes if chat else False)
        self.voice_notes.setEnabled(supported)
        rows.addWidget(
            SettingRow(
                "Voice notes",
                "Transcribe incoming recordings up to 2 minutes using Conversation → Listen.",
                self.voice_notes,
            )
        )
        self.reply_mode = QComboBox()
        self.reply_mode.setObjectName(slot.key("whatsapp_reply_mode"))
        self.reply_mode.setMinimumWidth(180)
        audio = whatsapp_voice.supported(source)
        for title, value in (
            ("Text", "text"),
            ("Adaptive", "adaptive"),
            ("Voice", "voice"),
            ("Voice + text", "both"),
        ):
            self.reply_mode.addItem(title, value)
            if not audio and value != "text":
                self.reply_mode.model().item(self.reply_mode.count() - 1).setEnabled(False)
        self.reply_mode.setCurrentIndex(
            self.reply_mode.findData(chat.reply_mode if chat else "text")
        )
        rows.addWidget(
            SettingRow(
                "Reply mode",
                "Adaptive mirrors voice notes. Conversation → Speak sets the voice. "
                "Cloud voices receive reply text."
                if audio
                else "Update roomkit-providers to send voice notes. Replies currently use text.",
                self.reply_mode,
            )
        )
        self.voice_hint = FeedbackLabel()
        self.voice_hint.setContentsMargins(20, 0, 20, 10)
        rows.addWidget(self.voice_hint)
        self.reply_mode.currentIndexChanged.connect(self._voice_hint)
        self.voice_notes.toggled.connect(self._voice_hint)
        self._voice_hint()
        calls_supported = whatsapp_calls.backend() is not None
        self.incoming_calls = SettingsToggle(
            "Answer my WhatsApp calls", chat.incoming_calls if chat else False
        )
        self.incoming_calls.setObjectName(slot.key("whatsapp_incoming_calls"))
        self.incoming_calls.setEnabled(calls_supported or self.incoming_calls.isChecked())
        rows.addWidget(
            SettingRow(
                "Answer my WhatsApp calls",
                "Auto-answer audio calls from your verified account only. Conversation "
                "providers receive audio and recent chat text. Chat remembers spoken replies."
                if calls_supported
                else whatsapp_calls.UPDATE,
                self.incoming_calls,
            )
        )
        self.hangup = QPushButton("Hang up")
        self.hangup.setAutoDefault(False)
        self.hangup.clicked.connect(
            lambda: whatsapp_chat.chat_service().for_slot(self.slot).hangup()
        )
        rows.addWidget(self.hangup, alignment=Qt.AlignmentFlag.AlignRight)
        self.call_text = QComboBox()
        self.call_text.setObjectName(slot.key("whatsapp_call_text"))
        self.call_text.addItem("When useful or requested", "useful")
        self.call_text.addItem("Only when I ask", "requested")
        self.call_text.addItem("Off", "off")
        self.call_text.setCurrentIndex(
            self.call_text.findData(chat.call_text if chat else "useful")
        )
        self.call_text.setEnabled(self.incoming_calls.isChecked())
        self.incoming_calls.toggled.connect(self.call_text.setEnabled)
        rows.addWidget(
            SettingRow(
                "Text me during calls",
                "Send useful details like addresses, hours and links to this private chat. "
                "The assistant can only text the verified caller.",
                self.call_text,
            )
        )
        self.web_search = SettingsToggle("Allow web search", chat.web_search if chat else False)
        rows.addWidget(
            SettingRow(
                "Allow web search",
                "Search in private chats and calls. Requires Search the web in Tools.",
                self.web_search,
            )
        )
        self.remember = SettingsToggle("Remember private chat", chat.remember if chat else False)
        rows.addWidget(
            SettingRow(
                "Remember private chat",
                "Encrypt 12 exchanges and up to 2 photos locally with the system keyring. "
                "Disabling this or changing photo or voice note access clears saved memory.",
                self.remember,
            )
        )
        self.clear_memory = QPushButton("Clear memory…")
        self.clear_memory.setAutoDefault(False)
        self.clear_memory.clicked.connect(self._clear_memory)
        rows.addWidget(
            SettingRow(
                "Private chat history",
                "Forget this conversation in Assistant. Messages stay in WhatsApp.",
                self.clear_memory,
            )
        )
        self.memory_status = FeedbackLabel()
        self.memory_status.setContentsMargins(20, 0, 20, 10)
        rows.addWidget(self.memory_status)
        layout.addWidget(self.options)
        self._ready = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._status)
        self.toggle.toggled.connect(self._status)
        self._status()

    def _voice_hint(self) -> None:
        mode = self.reply_mode.currentData()
        if mode == "text":
            self.voice_hint.set_status("")
        elif mode == "adaptive" and not self.voice_notes.isChecked():
            self.voice_hint.set_status(
                "Enable Voice notes to receive recordings, or start a text with /voice."
            )
        else:
            self.voice_hint.set_status(
                "Start a message with /voice or /text to change just that reply."
            )

    def _clear_memory(self) -> None:
        buttons = QMessageBox.StandardButton
        if (
            QMessageBox.question(
                self,
                "Clear private chat memory?",
                "Forget this owner's current and saved private chat immediately? "
                "New messages can start a new history. This cannot be undone.",
                buttons.Yes | buttons.Cancel,
                buttons.Cancel,
            )
            != buttons.Yes
        ):
            return
        service = whatsapp_chat.chat_service().for_slot(self.slot)
        if service.clear_memory():
            self.memory_status.set_status("Private chat memory cleared.")
        else:
            self.memory_status.set_status(service.memory_problem, "error")

    def reset(self) -> None:
        self.toggle.setChecked(False)
        self.remember.setChecked(False)
        self.thinking_reaction.setChecked(True)
        self.memory_status.set_status("")
        self.name.clear()
        self.typing.setChecked(True)
        self.photos.setChecked(False)
        self.voice_notes.setChecked(False)
        self.reply_mode.setCurrentIndex(0)
        self.incoming_calls.setChecked(False)
        self.call_text.setCurrentIndex(0)
        self.web_search.setChecked(False)

    def refresh(self, ready: bool) -> None:
        self._ready = ready
        self._status()

    def _status(self) -> None:
        enabled = self.toggle.isChecked()
        self.toggle.setEnabled(self._ready or enabled)
        self.options.setVisible(enabled)
        service = whatsapp_chat.chat_service().for_slot(self.slot)
        self.hangup.setVisible(service.on_call)
        text = ""
        if enabled:
            if not self.timer.isActive():
                self.timer.start(1000)
            text = (
                service.memory_problem or service.status
                if service.listening_to_owner
                else (service.problem or "Close Settings to start private replies.")
            )
        else:
            self.timer.stop()
            if service.listening_to_owner:
                text = "Close Settings to stop private replies."
        if text != self.status.text():
            self.status.set_status(text)

    def serialize(self, access: Access | None) -> str:
        if not self.toggle.isChecked() or not access or not access.chat_grant:
            return "{}"
        return OwnerChat(
            grant=access.chat_grant,
            name=" ".join(self.name.text().split()) or "Assistant",
            typing=self.typing.isChecked(),
            thinking_reaction=self.thinking_reaction.isChecked(),
            remember=self.remember.isChecked(),
            photos=self.photos.isChecked(),
            voice_notes=self.voice_notes.isChecked(),
            reply_mode=self.reply_mode.currentData(),
            incoming_calls=self.incoming_calls.isChecked(),
            call_text=self.call_text.currentData(),
            web_search=self.web_search.isChecked(),
        ).model_dump_json()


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
        self.private_chat = _OwnerChatSettings(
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
            whatsapp_access.OWNER_CHAT: self.private_chat.serialize(self.access),
            whatsapp_access.ALERTS: self.alerts.isChecked()
            and bool(self.access and self.access.owner),
        }
