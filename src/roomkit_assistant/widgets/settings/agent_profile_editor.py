"""Agent identity, voice overrides and instructions scoped to outgoing calls."""

from __future__ import annotations

import json

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QLineEdit,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.agent_profiles import CONVERSATION, VOICE_KEYS, AgentProfile
from roomkit_assistant.constants import ATTITUDE_PRESETS
from roomkit_assistant.native_realtime import FISH_MODEL
from roomkit_assistant.settings import PHONE_INSTRUCTION_LIMIT
from roomkit_assistant.widgets.settings import realtime_catalogs as catalogs
from roomkit_assistant.widgets.settings.agent_assignments import AgentAssignments
from roomkit_assistant.widgets.settings.agent_memory import MemorySettings
from roomkit_assistant.widgets.settings.agent_permissions import PermissionPreview
from roomkit_assistant.widgets.settings.agent_text_model import AgentTextModel
from roomkit_assistant.widgets.settings.agent_tools import AgentTools
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    SettingsTabs,
    SettingsToggle,
    label,
)
from roomkit_assistant.widgets.settings.realtime_gpt_live import _live_models, _live_voices


def _choices(provider: str) -> tuple[list[str], list[tuple[str, str]]]:
    if provider == "openai_live":
        return _live_models(), _live_voices()
    lookup, models, voices = {
        "gemini": (catalogs.gemini_live, catalogs.GEMINI_MODELS, catalogs.GEMINI_VOICES),
        "openai": (catalogs.openai_realtime, catalogs.OPENAI_MODELS, catalogs.OPENAI_VOICES),
        "xai": (catalogs.xai_realtime, catalogs.XAI_MODELS, catalogs.XAI_VOICES),
    }[provider]
    return catalogs.sts_model_options(lookup, models), catalogs.voice_options(lookup, voices)


def _fields(section: SettingsSection, entries: tuple[tuple[str, QWidget], ...]) -> QGridLayout:
    fields = QGridLayout()
    fields.setContentsMargins(18, 16, 18, 16)
    fields.setHorizontalSpacing(16)
    fields.setVerticalSpacing(8)
    for index, (title, field) in enumerate(entries):
        field.setAccessibleName(title)
        field.setProperty("settingsFormField", True)
        field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        caption = label(title, "settingsRowTitle")
        caption.setBuddy(field)
        row, col = divmod(index, 2)
        span = 2 if col == 0 and index == len(entries) - 1 else 1
        fields.addWidget(caption, row * 2, col, 1, span)
        fields.addWidget(field, row * 2 + 1, col, 1, span)
        fields.setColumnStretch(col, 1)
    section.content.addLayout(fields)
    return fields


class ProfileEditor(QWidget):
    changed = Signal()

    def __init__(self, settings: dict) -> None:
        super().__init__()
        self._saved = {key: settings.get(key, "") for keys in VOICE_KEYS.values() for key in keys}
        self._loading = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(22)

        general = QWidget()
        basic = QVBoxLayout(general)
        basic.setContentsMargins(0, 0, 0, 0)
        basic.setSpacing(18)
        identity = SettingsSection("Identity")
        self.name = QLineEdit()
        self.name.setMaxLength(60)
        self.display_name = QLineEdit()
        self.display_name.setPlaceholderText("Use profile name")
        self.display_name.setMaxLength(60)
        fields = _fields(
            identity, (("Profile name", self.name), ("Assistant name", self.display_name))
        )
        self.name_warning = FeedbackLabel()
        fields.addWidget(self.name_warning, 2, 0, 1, 2)
        self.builtin = label(
            "This profile follows the global conversation and tool settings. "
            "Duplicate it to customize models, personality and tools.",
            "settingsHint",
        )
        fields.addWidget(self.builtin, 3, 0, 1, 2)
        basic.addWidget(identity)
        self.text = AgentTextModel(settings)
        self.text.changed.connect(self._changed)
        basic.addWidget(self.text)

        voice = SettingsSection(
            "Live and calls",
            "Used for Live, outgoing calls and assigned WhatsApp audio calls.",
        )
        self.provider = QComboBox()
        self.provider.addItem("Follow Conversation", "")
        for title_text, key in catalogs.PROVIDERS:
            if key in VOICE_KEYS:
                self.provider.addItem(title_text, key)
        self.model = QComboBox()
        self.voice = QComboBox()
        _fields(
            voice,
            (
                ("Voice provider", self.provider),
                ("Voice model", self.model),
                ("Voice", self.voice),
            ),
        )
        basic.addWidget(voice)

        self.desktop = SettingsSection(
            "Chat and Live",
            "Private instructions for desktop chat, Live and your verified WhatsApp chat.",
        )
        self.personality = QComboBox()
        _fields(self.desktop, (("Personality", self.personality),))
        form = self.desktop.content
        self.prompt = QTextEdit()
        self.prompt.setAccessibleName("Desktop instructions")
        self.prompt.setAcceptRichText(False)
        self.prompt.setFixedHeight(110)
        self.prompt.setPlaceholderText("How should this agent help you in chat and Live?")
        box = QVBoxLayout()
        box.setContentsMargins(18, 0, 18, 16)
        box.addWidget(self.prompt)
        form.addLayout(box)
        basic.addWidget(self.desktop)
        self.tools = AgentTools(settings)
        self.memory = MemorySettings()
        self.memory.changed.connect(self._changed)
        self.refresh(settings)
        self.prompt.textChanged.connect(self._changed)
        self.display_name.textChanged.connect(self._changed)
        self.personality.currentIndexChanged.connect(self._changed)
        self.tools.changed.connect(self._changed)

        calls = SettingsSection(
            "Outgoing call instructions",
            "Use these instructions only for outgoing SIP and WhatsApp calls. "
            "Leave out credentials and private information.",
        )
        calls.content.setContentsMargins(18, 16, 18, 16)
        calls.content.setSpacing(8)
        self.instructions = QTextEdit()
        self.instructions.setAccessibleName("Outgoing call instructions")
        self.instructions.setAcceptRichText(False)
        self.instructions.setPlaceholderText(
            "Introduce yourself as my AI assistant and offer to take a message."
        )
        self.instructions.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.instructions.setFixedHeight(106)
        self.instruction_warning = FeedbackLabel()
        calls.add_widget(self.instructions)
        self.count = label("", "settingsHint")
        calls.content.addWidget(self.count, 0, Qt.AlignRight)
        calls.content.addWidget(self.instruction_warning)
        whatsapp = SettingsSection(
            "Shared WhatsApp instructions",
            "For approved guests and groups only. They can use a standard personality preset. "
            "Private instructions, custom personalities and desktop tools stay private.",
        )
        self.public_prompt = QTextEdit()
        self.public_prompt.setAccessibleName("Shared WhatsApp instructions")
        self.public_prompt.setPlaceholderText("How should this agent help guests and groups?")
        self.public_prompt.setAcceptRichText(False)
        self.public_prompt.setFixedHeight(116)
        self.public_prompt.textChanged.connect(self._changed)
        prompt_box = QWidget()
        prompt_layout = QVBoxLayout(prompt_box)
        prompt_layout.setContentsMargins(16, 16, 16, 16)
        prompt_layout.addWidget(self.public_prompt)
        whatsapp.add_widget(prompt_box)
        self.call_text = SettingsToggle("Text during WhatsApp calls", False)
        self.call_text.toggled.connect(self._changed)
        whatsapp.add_row(
            "Text during WhatsApp calls",
            "Allow details to be sent only to the caller when also permitted in that chat. "
            "Web search requires Search the web in Tools and permission in the private chat.",
            self.call_text,
        )
        self.permissions = PermissionPreview()
        self.assignments = AgentAssignments()
        self.tabs = SettingsTabs(
            [
                ("Profile", general),
                ("Tools", self.tools),
                ("Outgoing calls", calls),
                ("WhatsApp", whatsapp),
                ("Permissions", self.permissions),
                ("Used in", self.assignments),
                ("Memory", self.memory),
            ]
        )
        self.tabs.bar.setProperty("agentTabs", True)
        layout.addWidget(self.tabs)

        self.provider.currentIndexChanged.connect(self._provider_changed)
        self.name.textChanged.connect(self._changed)
        self.instructions.textChanged.connect(self._changed)
        self.model.currentIndexChanged.connect(self._changed)
        self.voice.currentIndexChanged.connect(self._changed)
        self.voice.editTextChanged.connect(self._changed)

    def refresh(self, settings: dict) -> None:
        self.memory.refresh(settings)
        self.text.refresh(settings)
        self.tools.refresh(settings)
        current = self.personality.currentData() or ""
        try:
            custom = json.loads(settings.get("custom_attitudes", "[]"))
        except (TypeError, ValueError):
            custom = []
        names = [name for name, _ in ATTITUDE_PRESETS]
        if isinstance(custom, list):
            names.extend(
                item["name"]
                for item in custom
                if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]
            )
        with QSignalBlocker(self.personality):
            self.personality.clear()
            self.personality.addItem("None", "")
            for name in names:
                self.personality.addItem(name, name)
            self._select_personality(current)

    def _select_personality(self, name: str) -> None:
        if self.personality.findData(name) < 0:
            self.personality.addItem(f"Unavailable · {name}", name)
        self.personality.setCurrentIndex(self.personality.findData(name))

    def show_profile(self, profile: AgentProfile) -> None:
        self._loading = True
        builtin = profile.id == CONVERSATION
        self.tabs.bar.setCurrentIndex(0)
        self.tabs.bar.setTabVisible(1, not builtin)
        self.tabs.bar.setTabVisible(3, not builtin)
        self.public_prompt.setPlainText(profile.whatsapp_instructions)
        self.call_text.setChecked(profile.whatsapp_call_text)
        self.desktop.setVisible(not builtin)
        self.display_name.setReadOnly(builtin)
        self.display_name.setText(profile.display_name)
        self.text.show_profile(profile)
        self.memory.show_profile(profile)
        self._select_personality(profile.personality)
        self.prompt.setPlainText(profile.instructions)
        self.tools.select(profile.tools, profile.permissions)
        self.builtin.setVisible(builtin)
        self.name.setReadOnly(builtin)
        self.name.setText(profile.name)
        self.name_warning.set_status("")
        self.provider.setEnabled(not builtin)
        with QSignalBlocker(self.provider):
            self.provider.setCurrentIndex(self.provider.findData(profile.provider))
        self._fill(profile)
        self.instructions.setPlainText(profile.call_instructions)
        self._loading = False
        self._check_length()

    def _provider_changed(self) -> None:
        self._loading = True
        self._fill()
        self._loading = False
        self._changed()

    def _check_length(self) -> None:
        length = len(self.instructions.toPlainText().strip())
        self.count.setText(f"{length:,} / {PHONE_INSTRUCTION_LIMIT:,}")
        over = length - PHONE_INSTRUCTION_LIMIT
        self.instruction_warning.set_status(
            f"Remove {over} characters to use this profile for calls." if over > 0 else "", "error"
        )

    def _changed(self) -> None:
        if not self._loading:
            self._check_length()
            self.changed.emit()

    def _fill(self, profile: AgentProfile | None = None) -> None:
        key = self.provider.currentData()
        for combo in (self.model, self.voice):
            combo.clear()
            combo.setEnabled(bool(key))
        self.voice.setEditable(key == "fish_audio")
        if not key:
            for combo in (self.model, self.voice):
                combo.addItem("From Conversation")
            return
        model_key, voice_key = VOICE_KEYS[key]
        model = profile.model if profile else self._saved[model_key]
        voice = profile.voice if profile else self._saved[voice_key]
        if key == "fish_audio":
            self.model.addItem(FISH_MODEL)
            self.voice.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            line = self.voice.lineEdit()
            if line is not None:
                line.setPlaceholderText("Optional Fish Audio voice ID")
            if self._saved[voice_key]:
                self.voice.addItem(self._saved[voice_key])
            self.voice.setEditText(voice)
            return
        models, voices = _choices(key)
        catalogs.populate_model_combo(self.model, models, model)
        if voice and all(vid != voice for vid, _ in voices):
            voices = [(voice, ""), *voices]
        catalogs.populate_voice_combo(self.voice, voices, voice)

    def values(self) -> dict:
        provider = self.provider.currentData()
        voice = self.voice.currentData() or ""
        if provider == "fish_audio":
            voice = self.voice.currentText().strip()
        return {
            **self.text.values(),
            "memory": self.memory.values(),
            "name": self.name.text().strip(),
            "display_name": self.display_name.text().strip(),
            "instructions": self.prompt.toPlainText(),
            "personality": self.personality.currentData() or "",
            "tools": self.tools.values(),
            "permissions": self.tools.permissions,
            "whatsapp_instructions": self.public_prompt.toPlainText(),
            "whatsapp_call_text": self.call_text.isChecked(),
            "provider": provider,
            "model": self.model.currentText() if provider else "",
            "voice": voice,
            "call_instructions": self.instructions.toPlainText(),
        }
