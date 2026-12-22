"""A per-agent text model, sharing the provider setup in Conversation."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QComboBox, QGridLayout, QSizePolicy

from roomkit_assistant.agent_profiles import CONVERSATION, AgentProfile, valid_text_model
from roomkit_assistant.features import AI_PROVIDER_FEATURES
from roomkit_assistant.providers import LLM_PROVIDERS, MODEL_FIELDS, llm_settings
from roomkit_assistant.task_model import provider_model_label
from roomkit_assistant.text_chat import text_chat_unavailable
from roomkit_assistant.widgets.settings import llm_fields
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    label,
    navigation_link,
)
from roomkit_assistant.widgets.settings.feature_hints import populate_provider_combo


def _model_combo(provider: str, model: str) -> QComboBox:
    if provider in ("anthropic", "openai", "gemini"):
        return llm_fields.cloud_model_combo(provider, model)
    if provider == "llamacpp":
        from roomkit_assistant.providers.llamacpp import DEFAULT_MODEL

        return llm_fields.GGUFCombo(model or DEFAULT_MODEL, "Repository or GGUF path")
    if provider == "uzu":
        from roomkit_assistant.mirai_models import DEFAULT_MODEL as MIRAI_MODEL

        return llm_fields.MiraiCombo(model or MIRAI_MODEL, "Mirai model ID")
    combo = QComboBox()
    if provider:
        combo.setEditable(True)
        combo.setEditText(model)
        if line := combo.lineEdit():
            line.setPlaceholderText("Enter a model ID")
    else:
        combo.addItem(model)
        combo.setEnabled(False)
    return combo


class AgentTextModel(SettingsSection):
    changed = Signal()

    def __init__(self, settings: dict) -> None:
        super().__init__(
            "Text replies",
            "Used for desktop chat and assigned WhatsApp chats. "
            "Provider keys and server settings are shared.",
        )
        self._settings = settings
        self._profile: AgentProfile | None = None
        self._choices: dict[str, str] = {}
        self._grid = QGridLayout()
        self._grid.setContentsMargins(18, 16, 18, 16)
        self._grid.setHorizontalSpacing(16)
        self._grid.setVerticalSpacing(8)
        self.content.addLayout(self._grid)
        self.provider = QComboBox()
        self.provider.addItem("Follow Text chat", "")
        populate_provider_combo(self.provider, LLM_PROVIDERS, AI_PROVIDER_FEATURES)
        for index, (_, key) in enumerate(LLM_PROVIDERS, 1):
            self.provider.setItemData(index, key)
        self.model = QComboBox()
        self._labels = [
            label(title, "settingsRowTitle") for title in ("Text provider", "Text model")
        ]
        for col, field in enumerate((self.provider, self.model)):
            self._grid.addWidget(self._labels[col], 0, col)
            self._grid.setColumnStretch(col, 1)
            self._field(col, field)
        self.list_models = navigation_link("List ChatGPT models")
        self.list_models.clicked.connect(self._list_models)
        self.list_models.hide()
        self._grid.addWidget(self.list_models, 2, 1, Qt.AlignLeft)
        self.note = FeedbackLabel()
        self.warning = FeedbackLabel()
        self._grid.addWidget(self.note, 3, 0, 1, 2)
        self._grid.addWidget(self.warning, 4, 0, 1, 2)
        self.provider.currentIndexChanged.connect(self._provider_changed)

    def _field(self, col: int, field: QComboBox) -> None:
        field.setAccessibleName(self._labels[col].text())
        field.setProperty("settingsFormField", True)
        field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._labels[col].setBuddy(field)
        self._grid.addWidget(field, 1, col)

    def _list_models(self) -> None:
        if isinstance(self.model, llm_fields.MiraiCombo):
            self.model.store.refresh(force=True)
            return
        self.list_models.hide()
        llm_fields.list_chatgpt_models(self.model, self.note, self._settings)

    def _mirai_status(self) -> None:
        if not isinstance(self.model, llm_fields.MiraiCombo):
            return
        store = self.model.store
        self.list_models.setEnabled(store.loading is None)
        if store.loading:
            self.note.set_status("Checking installed Mirai models…", "active")
        elif store.error:
            self.note.set_status(store.error, "error")
        else:
            self.note.set_status("" if self.model.count() else "No Mirai models installed.")

    def show_profile(self, profile: AgentProfile) -> None:
        self._profile = profile
        self._choices.clear()
        self.provider.setEnabled(profile.id != CONVERSATION)
        with QSignalBlocker(self.provider):
            self.provider.setCurrentIndex(self.provider.findData(profile.text_provider))
        self._fill(profile.text_model)

    def refresh(self, settings: dict) -> None:
        self._settings = settings
        if self._profile:
            if self.provider.currentData():
                self._check()
            else:
                self._fill("")

    def _provider_changed(self) -> None:
        key = self.provider.currentData()
        self._fill(
            self._choices.get(key)
            or self._settings.get(f"text_{key}_model")
            or self._settings.get(f"vc_{key}_model")
            or ""
        )
        self.changed.emit()

    def _fill(self, model: str) -> None:
        key = self.provider.currentData()
        if not key:
            config = llm_settings(self._settings, "text")
            provider = config.get("vc_llm_provider", "anthropic")
            model = (
                provider_model_label(provider, config.get(f"vc_{provider}_model"))
                if provider in MODEL_FIELDS
                else "Choose a model in Text chat"
            )
        # Each ChatGPT request owns its combo. Discard late answers after switching.
        self.model.blockSignals(True)
        self._grid.removeWidget(self.model)
        self.model.hide()
        self.model.deleteLater()
        self.note.setText("")
        self.list_models.setVisible(key in ("chatgpt", "uzu"))
        self.list_models.setEnabled(True)
        self.list_models.setText("Refresh Mirai models" if key == "uzu" else "List ChatGPT models")
        self.model = _model_combo(key, model)
        if isinstance(self.model, llm_fields.MiraiCombo):
            self.model.refilled.connect(self._mirai_status)
            self.model.store.refresh()
            self._mirai_status()
        if not key:
            self.model.setToolTip(model)
        self.model.setInsertPolicy(QComboBox.NoInsert)
        self._field(1, self.model)
        self.setTabOrder(self.provider, self.model)
        if self.model.isEditable():
            self.model.currentTextChanged.connect(self._edited)
        else:
            self.model.currentIndexChanged.connect(self._edited)
        self._check()

    def _edited(self) -> None:
        self._check()
        self.changed.emit()

    def _check(self) -> None:
        if not self._profile:
            return
        provider = self.provider.currentData()
        model = ""
        if provider:
            model = (
                self.model.currentText().strip()
                if self.model.isEditable()
                else llm_fields.cloud_model(self.model)
            )
        if provider and not valid_text_model(model):
            request = (
                "Choose a ChatGPT model or enter its ID."
                if provider == "chatgpt"
                else "Enter a valid model ID or local file path."
            )
            self.warning.set_status(f"{request} The previous choice will be kept.", "error")
            return
        if provider:
            self._choices[provider] = model
        self._profile = self._profile.model_copy(
            update={"text_provider": provider, "text_model": model}
        )
        reason = text_chat_unavailable(self._profile.text_settings(self._settings))
        self.warning.set_status(reason, "error")

    def values(self) -> dict[str, str]:
        assert self._profile is not None
        return {
            "text_provider": self._profile.text_provider,
            "text_model": self._profile.text_model,
        }
