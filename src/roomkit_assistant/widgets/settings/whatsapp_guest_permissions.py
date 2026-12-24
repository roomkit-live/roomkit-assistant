"""Private WhatsApp capabilities for the selected guest, independent of the owner."""

from __future__ import annotations

from PySide6.QtWidgets import QComboBox

from roomkit_assistant import whatsapp_calls, whatsapp_chat, whatsapp_voice
from roomkit_assistant.whatsapp_access import Identity
from roomkit_assistant.whatsapp_guests import GuestPermissions, Guests
from roomkit_assistant.widgets.settings.controls import SettingsSection, SettingsToggle
from roomkit_assistant.widgets.settings.whatsapp_agent import WhatsAppAgentPicker


class GuestPermissionsEditor(SettingsSection):
    def __init__(self, policy: Guests | None) -> None:
        super().__init__(
            "Permissions for this guest",
            "Changes apply to the selected guest when you click Done. "
            "New guests start with text only. Each conversation stays separate.",
        )
        self.agent = WhatsAppAgentPicker("guest", None)
        self.add_widget(self.agent)
        self._options = {p.guest: p for p in policy.permissions} if policy else {}
        self._guest: Identity | None = None
        source = whatsapp_chat.source_type()
        self._media = whatsapp_chat.supports_private_media(source)
        self._calls = whatsapp_calls.backend() is not None
        self.photos = SettingsToggle("Photos", False)
        self.add_row(
            "Photos",
            "Share photos with this chat’s vision model for follow-up questions."
            if self._media
            else "Update roomkit-providers to receive photos.",
            self.photos,
        )
        self.voice_notes = SettingsToggle("Voice notes", False)
        self.add_row(
            "Voice notes",
            "Transcribe recordings up to 2 minutes with Conversation → Listen."
            if self._media
            else "Update roomkit-providers to receive voice notes.",
            self.voice_notes,
        )
        self.reply_mode = QComboBox()
        self.reply_mode.setMinimumWidth(180)
        for title, value in (
            ("Text", "text"),
            ("Adaptive", "adaptive"),
            ("Voice", "voice"),
            ("Voice + text", "both"),
        ):
            self.reply_mode.addItem(title, value)
            if value != "text" and not whatsapp_voice.supported(source):
                self.reply_mode.model().item(self.reply_mode.count() - 1).setEnabled(False)
        self.add_row(
            "Reply mode",
            "Adaptive replies to voice notes with audio when Voice notes is on. "
            "Voice replies use Conversation → Speak.",
            self.reply_mode,
        )
        self.incoming_calls = SettingsToggle("Answer audio calls", False)
        self.add_row(
            "Answer audio calls",
            "Auto-answer this guest. Providers receive audio and, if the profile allows, "
            "recent text from this guest’s chat. ElevenLabs never answers guests."
            if self._calls
            else whatsapp_calls.UPDATE,
            self.incoming_calls,
        )
        self.call_text = QComboBox()
        self.call_text.addItem("Off", "off")
        self.call_text.addItem("Only when asked", "requested")
        self.call_text.addItem("When useful or requested", "useful")
        self.add_row(
            "Text during calls",
            "The assistant can send details only to this guest during their call.",
            self.call_text,
        )
        self.incoming_calls.toggled.connect(self.call_text.setEnabled)
        self.web_search = SettingsToggle("Allow web search", False)
        self.add_row(
            "Allow web search",
            "Send public queries from this guest’s chat and calls to your search service. "
            "Requires Search the web in Tools.",
            self.web_search,
        )

    def _save(self) -> None:
        guest = self._guest
        if not guest:
            return
        calls = self.incoming_calls.isChecked()
        selected = GuestPermissions(
            guest=guest,
            agent_id=self.agent.key,
            photos=self.photos.isChecked(),
            voice_notes=self.voice_notes.isChecked(),
            reply_mode=self.reply_mode.currentData(),
            incoming_calls=calls,
            call_text=self.call_text.currentData() if calls else "off",
            web_search=self.web_search.isChecked(),
        )
        if selected == GuestPermissions(guest=guest):
            self._options.pop(guest, None)
        else:
            self._options[guest] = selected

    def select(self, guest: Identity | None) -> None:
        self._save()
        self._guest = guest
        self.setVisible(guest is not None)
        if not guest:
            return
        selected = self._options.get(guest) or GuestPermissions(guest=guest)
        self.agent.select(selected.agent_id)
        self.photos.setChecked(selected.photos)
        self.photos.setEnabled(self._media or selected.photos)
        self.voice_notes.setChecked(selected.voice_notes)
        self.voice_notes.setEnabled(self._media or selected.voice_notes)
        self.reply_mode.setCurrentIndex(self.reply_mode.findData(selected.reply_mode))
        self.web_search.setChecked(selected.web_search)
        self.incoming_calls.setChecked(selected.incoming_calls)
        self.incoming_calls.setEnabled(self._calls or selected.incoming_calls)
        self.call_text.setEnabled(selected.incoming_calls)
        self.call_text.setCurrentIndex(self.call_text.findData(selected.call_text))

    def set_agent(self, guest: Identity, key: str | None) -> None:
        if guest == self._guest:
            self.agent.select(key)
            self._save()
            return
        base = GuestPermissions(guest=guest)
        updated = self._options.get(guest, base).model_copy(update={"agent_id": key})
        if updated == base:
            self._options.pop(guest, None)
        else:
            self._options[guest] = updated

    def forget(self, guest: Identity | None = None) -> None:
        if guest is None:
            self._options.clear()
        else:
            self._options.pop(guest, None)
        if guest is None or self._guest == guest:
            self._guest = None

    def values(self, approved: list[Identity]) -> tuple[GuestPermissions, ...]:
        self._save()
        return tuple(self._options[g] for g in approved if g in self._options)
