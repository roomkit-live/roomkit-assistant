"""Wake phrases, the model that hears it, and quiet-conversation preferences."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import Qt, QTime, Signal, Slot
from PySide6.QtWidgets import QComboBox, QLineEdit, QSpinBox, QTimeEdit, QWidget

from roomkit_assistant.features import WAKE_ENGINE_FEATURES
from roomkit_assistant.wakeword import playback
from roomkit_assistant.wakeword.phrase import (
    not_ready_reason,
    phrase_error,
    split_phrases,
    wake_engine,
)
from roomkit_assistant.widgets.install_offer import InstallOffer
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    SettingsToggle,
    label,
    navigation_link,
    page_layout,
)
from roomkit_assistant.widgets.settings.model_jobs import model_downloads
from roomkit_assistant.widgets.settings.model_library import tinyasr_wake_model, wakeword_model
from roomkit_assistant.widgets.settings.models_widgets import _ModelRow

_ENGINES = (
    (
        "Kroko",
        "kroko",
        "Confuses similar phrases less often. Its model is free for noncommercial use only.",
    ),
    (
        "TinyASR",
        "tinyasr",
        "Commercial use allowed. Little work in silence and less memory. "
        "Similar phrases may activate it more often.",
    ),
)
_SENSITIVITY = (
    ("Cautious", "cautious", "Fewer accidental activations; you may need to repeat the phrase."),
    ("Balanced", "balanced", "A balance between recognition and accidental activations."),
    (
        "Responsive",
        "responsive",
        "Recognizes more variations; similar sounds may also activate it.",
    ),
)


class _WakeWordPage(QWidget):
    navigate_requested = Signal(str)

    def __init__(self, settings: dict, parent=None) -> None:
        super().__init__(parent)
        self._runner = model_downloads()
        layout = page_layout(
            self,
            "Wake Word",
            "Start a conversation with a phrase you type. Detection runs on this device.",
        )
        phrase = SettingsSection("Your wake phrases")
        self._phrases = QLineEdit(str(settings.get("wakeword_phrases", "")))
        self._phrases.setPlaceholderText("Hey Marcel, OK Marcel")
        self._phrases.setMinimumWidth(220)
        phrase.add_row(
            "Wake phrases",
            "Use at least five spoken sounds per French phrase. Separate phrases with commas.",
            self._phrases,
        )
        self._status = FeedbackLabel()
        self._status.setContentsMargins(20, 0, 20, 16)
        phrase.content.addWidget(self._status)
        layout.addWidget(phrase)

        model = SettingsSection("Local model")
        self._engine = QComboBox()
        for title, value, _description in _ENGINES:
            self._engine.addItem(title, value)
        self._engine.setCurrentIndex(
            self._engine.findData(wake_engine(settings.get("wakeword_engine")))
        )
        model.add_row("Recognizer", "What listens for your phrase.", self._engine)
        self._engine_hint = label("", "settingsHint")
        self._engine_hint.setContentsMargins(18, 0, 18, 16)
        model.content.addWidget(self._engine_hint)
        self.component_offer = InstallOffer("wakeword")
        self.component_offer.installed.connect(self.refresh)
        model.content.addWidget(self.component_offer)
        self._model_rows = {
            "kroko": _ModelRow(wakeword_model(), allow_delete=False),
            "tinyasr": _ModelRow(tinyasr_wake_model(), allow_delete=False),
        }
        for row in self._model_rows.values():
            row.action_btn.clicked.connect(partial(self._start_download, row))
            model.content.addWidget(row)
        layout.addWidget(model)
        self.models_link = navigation_link("Manage files in Models & components →")
        self.models_link.clicked.connect(lambda: self.navigate_requested.emit("models"))
        layout.addWidget(self.models_link, 0, Qt.AlignLeft)

        activation = SettingsSection("Hands-free activation")
        self._enabled = SettingsToggle(
            "Listen for the wake word", bool(settings.get("wakeword_enabled", False))
        )
        activation.add_row(
            "Listen for the wake word",
            "Listening resumes after Settings closes. "
            "It pauses during conversations and dictation. "
            "For music or background noise, choose Noise reduction in Audio & voice.",
            self._enabled,
        )
        playback_label = "Cancel Mac playback echo"
        self._playback = SettingsToggle(
            playback_label, bool(settings.get("wakeword_cancel_playback", False))
        )
        available = playback.available()
        activation.add_row(
            playback_label,
            (
                "Use stereo audio from all other apps, including browsers and calls, while "
                "listening for the wake word. The reference stays in memory on this Mac. "
                "Requires System Audio Recording permission."
                if available
                else "Requires roomkit-devices on an Apple silicon Mac with macOS 14.2 or later."
            ),
            self._playback,
        )
        self._playback_status = FeedbackLabel()
        self._playback_status.setContentsMargins(18, 0, 18, 16)
        activation.content.addWidget(self._playback_status)
        self._playback.toggled.connect(self._update_playback)
        self._update_playback()
        self._sensitivity = QComboBox()
        for title, value, _description in _SENSITIVITY:
            self._sensitivity.addItem(title, value)
        index = self._sensitivity.findData(settings.get("wakeword_sensitivity", "balanced"))
        self._sensitivity.setCurrentIndex(index if index >= 0 else 1)
        activation.add_row(
            "Sensitivity", "How closely speech must match your phrase.", self._sensitivity
        )
        self._sensitivity_hint = label("", "settingsHint")
        self._sensitivity_hint.setContentsMargins(18, 0, 18, 16)
        activation.content.addWidget(self._sensitivity_hint)
        self._sensitivity.currentIndexChanged.connect(self._update_sensitivity)
        self._update_sensitivity()
        layout.addWidget(activation)

        hangup = SettingsSection(
            "End quiet conversations",
            "For Live conversations started by a wake phrase or an automation. "
            "Manual sessions stay open until you end them.",
        )
        self._hangup_enabled = SettingsToggle(
            "Automatic hangup", bool(settings.get("idle_hangup_enabled", False))
        )
        hangup.add_row(
            "Automatic hangup",
            "End a quiet session when neither the assistant nor a tool is working.",
            self._hangup_enabled,
        )
        self._hangup_seconds = QSpinBox()
        self._hangup_seconds.setRange(5, 300)
        self._hangup_seconds.setSuffix(" s")
        self._hangup_seconds.setValue(int(settings.get("idle_hangup_seconds", 15) or 15))
        self._hangup_seconds.setEnabled(self._hangup_enabled.isChecked())
        self._hangup_enabled.toggled.connect(self._hangup_seconds.setEnabled)
        hangup.add_row(
            "Quiet period", "Wait this long before ending the session.", self._hangup_seconds
        )
        layout.addWidget(hangup)
        quiet = SettingsSection(
            "Quiet hours for automations",
            "Use local time. During quiet hours, audio automations run in writing. "
            "You can still start Live yourself or use the wake word.",
        )
        self.quiet_enabled = SettingsToggle(
            "Quiet hours", bool(settings.get("event_quiet_enabled", True))
        )
        quiet.add_row("Quiet hours", "Keep event announcements silent.", self.quiet_enabled)
        self.quiet_start = QTimeEdit()
        self.quiet_end = QTimeEdit()
        for widget, key, title, default in (
            (self.quiet_start, "event_quiet_start", "From", "22:00"),
            (self.quiet_end, "event_quiet_end", "Until", "08:00"),
        ):
            widget.setDisplayFormat("HH:mm")
            widget.setTime(QTime.fromString(settings.get(key, default), "HH:mm"))
            widget.setEnabled(self.quiet_enabled.isChecked())
            self.quiet_enabled.toggled.connect(widget.setEnabled)
            quiet.add_row(title, "", widget)
        layout.addWidget(quiet)
        layout.addStretch()
        self._engine.currentIndexChanged.connect(self.refresh)
        self._phrases.textChanged.connect(self.refresh)
        self._enabled.toggled.connect(self.refresh)
        self._runner.changed.connect(self._download_changed)
        self.refresh()

    @Slot()
    def refresh(self) -> None:
        typed = self._phrases.text()
        engine = self._engine.currentData()
        self._engine_hint.setText(_ENGINES[self._engine.currentIndex()][2])
        for key, row in self._model_rows.items():
            row.setVisible(key == engine)
        missing = not_ready_reason(typed, engine)
        download = self._runner.states.get(self._model_row.model.id)
        # A missing file must not erase the stored choice, or prevent switching it off.
        self._enabled.setEnabled(missing is None or self._enabled.isChecked())
        if missing is None:
            ready = "Ready." if self._enabled.isChecked() else "Ready: switch listening on below."
            self._status.set_status(ready, "success")
        elif phrase_error(typed):
            self._status.set_status(missing, "error" if typed.strip() else "neutral")
        elif download is not None and download.phase != "error":
            self._status.set_status("The model is downloading. It goes on if you close Settings.")
        else:
            self._status.set_status(missing)
        self._model_row.refresh(download)
        self.component_offer.set_feature(WAKE_ENGINE_FEATURES[engine])

    @property
    def _model_row(self) -> _ModelRow:
        """The model of the recognizer that is chosen."""
        return self._model_rows[self._engine.currentData()]

    def _start_download(self, row: _ModelRow) -> None:
        self._runner.start(row.model)

    @Slot(str)
    def _download_changed(self, model_id: str) -> None:
        if model_id == self._model_row.model.id:
            self.refresh()

    def _update_sensitivity(self) -> None:
        self._sensitivity_hint.setText(_SENSITIVITY[self._sensitivity.currentIndex()][2])

    def _update_playback(self) -> None:
        enabled = self._playback.isChecked()
        available = playback.available()
        self._playback.setEnabled(available or enabled)
        if enabled and available and playback.permission_denied():
            self._playback_status.set_status(
                "Echo cancellation is unavailable. Allow this app in System Settings → "
                "Privacy & Security → Screen & System Audio Recording, then restart it.",
                "error",
            )
        else:
            self._playback_status.clear()
            self._playback_status.hide()

    def get_settings(self) -> dict:
        return {
            "wakeword_enabled": self._enabled.isChecked(),
            "wakeword_engine": self._engine.currentData(),
            "wakeword_cancel_playback": self._playback.isChecked(),
            "wakeword_phrases": ", ".join(split_phrases(self._phrases.text())),
            "wakeword_sensitivity": self._sensitivity.currentData(),
            "idle_hangup_enabled": self._hangup_enabled.isChecked(),
            "idle_hangup_seconds": self._hangup_seconds.value(),
            "event_quiet_enabled": self.quiet_enabled.isChecked(),
            "event_quiet_start": self.quiet_start.time().toString("HH:mm"),
            "event_quiet_end": self.quiet_end.time().toString("HH:mm"),
        }
