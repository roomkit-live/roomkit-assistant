"""Small phone profile editor. The default follows Conversation settings."""

from __future__ import annotations

import json
from dataclasses import asdict, replace

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.phone_profiles import VOICE_KEYS, PhoneProfile, load_profiles, valid_name
from roomkit_assistant.widgets.settings import realtime_catalogs as catalogs
from roomkit_assistant.widgets.settings.controls import label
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


class PhoneProfiles(QWidget):
    def __init__(self, settings: dict, instructions: QTextEdit) -> None:
        super().__init__()
        self.instructions = instructions
        self.profiles = load_profiles(settings)
        self._saved = {key: settings.get(key, "") for keys in VOICE_KEYS.values() for key in keys}
        self._active = ""
        self.choice = QComboBox()
        self.choice.setObjectName("phone_profile")
        self.choice.addItem("Conversation", "")
        for name in self.profiles:
            if name:
                self.choice.addItem(name, name)
        self.choice.setCurrentIndex(
            max(0, self.choice.findData(settings.get("phone_profile", "")))
        )
        self.choice.currentIndexChanged.connect(self._switch)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        title = label("Phone agent", "settingsRowTitle")
        title.setBuddy(self.choice)
        layout.addWidget(title)
        row = QHBoxLayout()
        self.choice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        row.addWidget(self.choice, 1)
        add = QPushButton("New…")
        add.clicked.connect(self._add)
        row.addWidget(add)
        self.remove = QPushButton("Delete")
        self.remove.clicked.connect(self._delete)
        row.addWidget(self.remove)
        layout.addLayout(row)
        layout.addWidget(
            label(
                "Choose a default agent. You can switch agents when approving a call.",
                "settingsHint",
            )
        )
        self.options = QWidget()
        grid = QGridLayout(self.options)
        grid.setContentsMargins(0, 4, 0, 4)
        self.provider = QComboBox()
        self.provider.addItem("Use Conversation settings", "")
        for title_text, key in catalogs.PROVIDERS:
            if key in VOICE_KEYS:
                self.provider.addItem(title_text, key)
        self.model = QComboBox()
        self.voice = QComboBox()
        for index, (text, combo) in enumerate(
            (("Voice provider", self.provider), ("Model", self.model), ("Voice", self.voice))
        ):
            combo.setAccessibleName(text)
            combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            caption = label(text, "settingsRowTitle")
            caption.setBuddy(combo)
            grid.addWidget(caption, index, 0)
            grid.addWidget(combo, index, 1)
        grid.setColumnStretch(1, 1)
        self.provider.currentIndexChanged.connect(lambda: self._fill())
        layout.addWidget(self.options)
        self._show()

    def _fill(self, profile: PhoneProfile | None = None) -> None:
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

    def _save(self) -> None:
        provider = self.provider.currentData() if self._active else ""
        self.profiles[self._active] = PhoneProfile(
            self._active,
            provider,
            self.model.currentText() if provider else "",
            self.voice.currentData() if provider else "",
            self.instructions.toPlainText(),
        )

    def _show(self) -> None:
        self._active = self.choice.currentData()
        profile = self.profiles[self._active]
        self.options.setVisible(bool(self._active))
        self.remove.setEnabled(bool(self._active))
        with QSignalBlocker(self.provider):
            self.provider.setCurrentIndex(self.provider.findData(profile.provider))
        self._fill(profile)
        self.instructions.setPlainText(profile.instructions)

    def _switch(self) -> None:
        self._save()
        self._show()

    def _add(self) -> None:
        name, accepted = QInputDialog.getText(self, "New phone agent", "Profile name")
        if not accepted:
            return
        name = name.strip()
        if not valid_name(name) or any(n.casefold() == name.casefold() for n in self.profiles):
            QMessageBox.warning(self, "Phone agent", "Use a unique name of 1–60 characters.")
            return
        self._save()
        self.profiles[name] = replace(self.profiles[self._active], name=name)
        self.choice.addItem(name, name)
        self.choice.setCurrentIndex(self.choice.count() - 1)

    def _delete(self) -> None:
        if not self._active:
            return
        buttons = QMessageBox.StandardButton
        if (
            QMessageBox.question(
                self,
                "Phone agent",
                "Delete the selected profile and its instructions?",
                buttons.Yes | buttons.Cancel,
                buttons.Cancel,
            )
            != buttons.Yes
        ):
            return
        del self.profiles[self._active]
        with QSignalBlocker(self.choice):
            self.choice.removeItem(self.choice.currentIndex())
            self.choice.setCurrentIndex(0)
        self._show()

    def get_settings(self) -> dict:
        self._save()
        return {
            "phone_profile": self._active,
            "phone_instructions": self.profiles[""].instructions,
            "phone_profiles": json.dumps(
                [asdict(p) for p in self.profiles.values() if p.name], ensure_ascii=False
            ),
        }
