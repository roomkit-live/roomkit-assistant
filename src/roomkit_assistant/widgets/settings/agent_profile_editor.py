"""Agent identity, voice overrides and instructions scoped to outgoing calls."""

from __future__ import annotations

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
from roomkit_assistant.settings import PHONE_INSTRUCTION_LIMIT
from roomkit_assistant.widgets.settings import realtime_catalogs as catalogs
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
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


class ProfileEditor(QWidget):
    changed = Signal()

    def __init__(self, settings: dict) -> None:
        super().__init__()
        self._saved = {key: settings.get(key, "") for keys in VOICE_KEYS.values() for key in keys}
        self._loading = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(22)

        identity = SettingsSection("Name and voice")
        fields = QGridLayout()
        fields.setContentsMargins(18, 16, 18, 16)
        fields.setHorizontalSpacing(16)
        fields.setVerticalSpacing(8)
        self.name = QLineEdit()
        self.name.setMaxLength(60)
        self.provider = QComboBox()
        self.provider.addItem("Follow Conversation", "")
        for title_text, key in catalogs.PROVIDERS:
            if key in VOICE_KEYS:
                self.provider.addItem(title_text, key)
        self.model = QComboBox()
        self.voice = QComboBox()
        for index, (title, field) in enumerate(
            (
                ("Profile name", self.name),
                ("Voice provider", self.provider),
                ("Model", self.model),
                ("Voice", self.voice),
            )
        ):
            field.setAccessibleName(title)
            field.setProperty("settingsFormField", True)
            field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            caption = label(title, "settingsRowTitle")
            caption.setBuddy(field)
            row, col = divmod(index, 2)
            fields.addWidget(caption, row * 2, col)
            fields.addWidget(field, row * 2 + 1, col)
            fields.setColumnStretch(col, 1)
        self.name_warning = FeedbackLabel()
        fields.addWidget(self.name_warning, 4, 0, 1, 2)
        self.builtin = label(
            "This built-in profile follows your Conversation settings. "
            "Duplicate it to choose a different model and voice.",
            "settingsHint",
        )
        fields.addWidget(self.builtin, 5, 0, 1, 2)
        identity.content.addLayout(fields)
        layout.addWidget(identity)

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
        layout.addWidget(calls)

        self.provider.currentIndexChanged.connect(self._provider_changed)
        self.name.textChanged.connect(self._changed)
        self.instructions.textChanged.connect(self._changed)
        self.model.currentIndexChanged.connect(self._changed)
        self.voice.currentIndexChanged.connect(self._changed)

    def show_profile(self, profile: AgentProfile) -> None:
        self._loading = True
        builtin = profile.id == CONVERSATION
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
        if not key:
            for combo in (self.model, self.voice):
                combo.addItem("From Conversation")
            return
        models, voices = _choices(key)
        model_key, voice_key = VOICE_KEYS[key]
        model = profile.model if profile else self._saved[model_key]
        voice = profile.voice if profile else self._saved[voice_key]
        catalogs.populate_model_combo(self.model, models, model)
        if voice and all(vid != voice for vid, _ in voices):
            voices = [(voice, ""), *voices]
        catalogs.populate_voice_combo(self.voice, voices, voice)

    def values(self) -> dict[str, str]:
        provider = self.provider.currentData()
        return {
            "name": self.name.text().strip(),
            "provider": provider,
            "model": self.model.currentText() if provider else "",
            "voice": self.voice.currentData() if provider else "",
            "call_instructions": self.instructions.toPlainText(),
        }
