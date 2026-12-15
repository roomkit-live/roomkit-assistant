"""Model, voice and short local preview for the Voice Channel's Phonon provider."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QHideEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant.tts import phonon
from roomkit_assistant.widgets.settings.controls import FeedbackLabel, label, navigation_link

# Suggestions work without fetching the catalog on the UI thread. The editable
# field also takes any name or ID recognized by the installed ptts release.
_SUGGESTIONS = {
    "fr": (
        "Noémie",
        "Coralie",
        "Tiphaine",
        "Maëlys",
        "Orianne",
        "Solène",
        "Augustin",
        "Arnaud",
        "Jules",
        "Baptiste",
        "Lucien",
        "Marius",
        "Ninon",
        "Lilou",
        "Hélène",
    ),
    "en": (
        "Zoey",
        "Juniper",
        "Everly",
        "Delia",
        "Easton",
        "Micah",
        "Trevor",
        *phonon.BUILTIN_VOICES,
    ),
}
_DEFAULT = "Model default"
_SAMPLE = {
    "fr": "Bonjour ! Votre train pour Montréal part à 14 h 30, voie numéro trois.",
    "en": "Hello! Your train to Toronto leaves at 2:30 PM from platform three.",
}


class PhononFields(QWidget):
    def __init__(self, settings: dict) -> None:
        super().__init__()
        self.token: Callable[[], str] = lambda: str(settings.get("huggingface_token") or "")
        self._device = settings.get("output_device")
        self._task: asyncio.Task[None] | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.model = QComboBox()
        self.model.setAccessibleName("Phonon model")
        for m in phonon.MODELS.values():
            self.model.addItem(f"{m.name} · {m.size}", m.key)
        # A checkpoint removed from the list must not prevent opening Settings.
        key = settings.get("vc_phonon_model")
        if key not in phonon.MODELS:
            key = phonon.default_model(settings)
        self.model.setCurrentIndex(self.model.findData(key))
        layout.addWidget(label("Model", "settingsFieldLabel"))
        layout.addWidget(self.model)
        self.terms = navigation_link("")
        self.terms.clicked.connect(self._open_terms)
        layout.addWidget(self.terms, 0, Qt.AlignLeft)

        layout.addWidget(label("Voice", "settingsFieldLabel"))
        row = QHBoxLayout()
        self.voice = QComboBox()
        self.voice.setAccessibleName("Phonon voice")
        self.voice.setInsertPolicy(QComboBox.NoInsert)
        self.voice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        row.addWidget(self.voice, 1)
        self.browse = QPushButton("Browse…")
        self.browse.setAutoDefault(False)
        self.browse.setAccessibleName("Open a Gradium Studio voice file")
        self.browse.clicked.connect(self._browse)
        row.addWidget(self.browse)
        layout.addLayout(row)
        self.hint = label("", "settingsHint")
        layout.addWidget(self.hint)
        self.preview = QPushButton("Preview voice")
        self.preview.setAutoDefault(False)
        self.preview.clicked.connect(self._toggle_preview)
        layout.addWidget(self.preview, 0, Qt.AlignLeft)
        self.feedback = FeedbackLabel()
        layout.addWidget(self.feedback)

        self._set_model()
        voice = settings.get("vc_phonon_voice") or ""
        if voice and key == settings.get("vc_phonon_model", key):
            self.voice.setCurrentText(voice)
        self.model.currentIndexChanged.connect(self._set_model)
        self.voice.currentTextChanged.connect(self._reset_preview)

    def _set_model(self) -> None:
        self._reset_preview()
        model = phonon.MODELS[self.model.currentData()]
        self.terms.setText(
            "CC BY-NC 4.0 · Noncommercial only ↗" if model.gated else "Apache 2.0 ↗"
        )
        self.voice.clear()
        self.voice.setEditable(not model.built_in_only)
        self.browse.setVisible(not model.built_in_only)
        if model.built_in_only:
            self.voice.addItems(list(phonon.BUILTIN_VOICES))
            hint = "This model speaks only its nine built-in voices."
        else:
            self.voice.addItems((_DEFAULT, *_SUGGESTIONS[model.language]))
            hint = (
                "Choose a voice, enter a catalog name or ID, or open a Studio .safetensors file."
            )
        if model.gated:
            hint += " To download, accept the linked terms and sign in under Providers & keys."
        self.hint.setText(hint)

    def _open_terms(self) -> None:
        model = phonon.MODELS[self.model.currentData()]
        QDesktopServices.openUrl(QUrl(f"https://huggingface.co/{model.repo}"))

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open a Gradium Studio voice", "", "Phonon voices (*.safetensors)"
        )
        if path:
            self.voice.setEditText(path)

    def get_settings(self) -> dict:
        voice = self.voice.currentText().strip()
        return {
            "vc_phonon_model": self.model.currentData(),
            "vc_phonon_voice": "" if voice == _DEFAULT else voice,
        }

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        self._reset_preview()
        super().hideEvent(event)

    def _reset_preview(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None
        self.preview.setText("Preview voice")
        self.feedback.setText("")

    def _toggle_preview(self) -> None:
        if self._task:
            self._reset_preview()
            return
        settings = {**self.get_settings(), "huggingface_token": self.token()}
        self.feedback.set_status("Preparing voice…")
        self.preview.setText("Stop preview")
        self._task = asyncio.get_event_loop().create_task(self._preview(settings))

    async def _preview(self, settings: dict) -> None:
        from roomkit_assistant.engine_vc_helpers import warm_up

        stop = threading.Event()
        try:
            await phonon.prepare(settings)
            tts, rate = phonon.create(settings)
            await warm_up(tts)
            try:
                text = _SAMPLE[phonon.selected(settings).language]
                pcm = b"".join([c.data async for c in tts.synthesize_stream(text)])
            finally:
                await tts.close()
            if not isValid(self):
                return
            self.feedback.set_status(text)
            await asyncio.to_thread(_play, pcm, rate, self._device, stop)
        except Exception as exc:
            if isValid(self) and self._task is asyncio.current_task():
                self.feedback.set_status(str(exc), "error")
        finally:
            stop.set()
            if isValid(self) and self._task is asyncio.current_task():
                self.preview.setText("Preview voice")
                self._task = None


def _play(pcm: bytes, rate: int, device: int | None, stop: threading.Event) -> None:
    """Keep PortAudio off the UI thread and leave the app's other streams alone."""
    import sounddevice as sd

    with sd.RawOutputStream(samplerate=rate, device=device, channels=1, dtype="int16") as stream:
        block = rate // 50 * 2
        for offset in range(0, len(pcm), block):
            if stop.is_set():
                stream.abort()
                return
            stream.write(pcm[offset : offset + block])
