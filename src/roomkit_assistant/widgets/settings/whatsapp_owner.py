"""Private chat, voice and memory settings for a verified WhatsApp owner."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import (
    whatsapp_access,
    whatsapp_calls,
    whatsapp_chat,
    whatsapp_media,
    whatsapp_voice,
)
from roomkit_assistant.whatsapp_access import Access, OwnerChat
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingRow,
    SettingsToggle,
)
from roomkit_assistant.widgets.settings.whatsapp_agent import WhatsAppAgentPicker


class OwnerChatSettings(QWidget):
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
                "welcome, then replies using the text model selected for this chat.",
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
        self.agent = WhatsAppAgentPicker("owner", chat.agent_id if chat else "")
        rows.addWidget(self.agent)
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
        self.agent.changed.connect(lambda: self.name.setEnabled(not self.agent.key))
        self.name.setEnabled(not self.agent.key)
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
                "This chat’s vision model can see up to 2 recent photos for follow-ups.",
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
                "Auto-answer audio calls from your verified account only. Providers receive "
                "audio. Calls and messages share recent exchanges if the profile allows."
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
                "Allow up to 12 exchanges and 2 photos to be encrypted locally with the system "
                "keyring. The agent profile can pause saving. "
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
        self.agent.select("")
        self.name.setEnabled(True)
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
            agent_id=self.agent.key or "",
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
