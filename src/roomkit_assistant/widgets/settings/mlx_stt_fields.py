"""MLX Audio model choice, sharing the downloads of Models & components."""

from collections.abc import Callable

from PySide6.QtCore import Qt, QUrl, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QComboBox, QPushButton, QVBoxLayout, QWidget

from roomkit_assistant import mlx_runtime, mlx_stt
from roomkit_assistant.model_licenses import MODEL_LICENSES
from roomkit_assistant.widgets.settings.controls import label, navigation_link
from roomkit_assistant.widgets.settings.model_combos import select_model
from roomkit_assistant.widgets.settings.model_jobs import model_downloads
from roomkit_assistant.widgets.settings.model_library import mlx_model


class MLXSTTFields(QWidget):
    def __init__(self, settings: dict) -> None:
        super().__init__()
        self.token: Callable[[], str] = lambda: str(settings.get("huggingface_token") or "")
        self.runner = model_downloads()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(label("STT Model", "settingsFieldLabel"))
        self.model = QComboBox()
        self.model.setAccessibleName("MLX Audio STT model")
        for item in mlx_stt.MODELS.values():
            self.model.addItem(f"{item.name} · 6-bit · {item.size}", item.id)
        saved = settings.get("vc_mlx_model")
        default = next((m for m in mlx_stt.MODELS.values() if m.downloaded()), mlx_stt.NANO)
        select_model(self.model, saved or default.id)
        layout.addWidget(self.model)
        self.terms = navigation_link("")
        self.terms.clicked.connect(self._open_terms)
        layout.addWidget(self.terms, 0, Qt.AlignLeft)
        self.download = QPushButton()
        self.download.setAutoDefault(False)
        self.download.clicked.connect(self._download)
        layout.addWidget(self.download, 0, Qt.AlignLeft)
        self.status = label("", "settingsHint")
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        self.previews = QCheckBox("Show live previews while I speak")
        self.previews.setChecked(settings.get("vc_mlx_previews", True))
        layout.addWidget(self.previews)
        layout.addWidget(
            label(
                "The full turn is transcribed after a pause. Previews may change. "
                "Each turn can last up to 30 seconds.",
                "settingsHint",
            )
        )
        self.model.currentIndexChanged.connect(self.refresh)
        self.runner.changed.connect(self._changed)
        self.refresh()

    @Slot(str)
    def _changed(self, key: str) -> None:
        model = mlx_stt.MODELS.get(self.model.currentData())
        if model and key == model.library_id:
            self.refresh()

    def _open_terms(self) -> None:
        model = mlx_stt.MODELS[self.model.currentData()]
        QDesktopServices.openUrl(QUrl(MODEL_LICENSES[model.library_id].url))

    def _download(self) -> None:
        model = mlx_stt.MODELS[self.model.currentData()]
        self.runner.start(mlx_model(model, self.token))

    @Slot()
    def refresh(self) -> None:
        model = mlx_stt.MODELS.get(self.model.currentData())
        self.download.hide()
        self.terms.setVisible(model is not None)
        if model is None:
            self.status.setText("This model is no longer in the catalog. Select another model.")
            return
        self.terms.setText(f"{MODEL_LICENSES[model.library_id].name} · Hugging Face ↗")
        state = self.runner.states.get(model.library_id)
        if state and state.phase in {"downloading", "resolving"}:
            self.status.setText(
                f"Downloading · {state.percent}%"
                if state.phase == "downloading"
                else "Preparing download…"
            )
        elif model.downloaded():
            self.status.setText("Downloaded · Runs locally on Apple silicon")
        else:
            self.download.setVisible(mlx_runtime.supported())
            self.download.setText(f"Download · {model.size}")
            self.status.setText(state.error if state else "")
        self.status.setVisible(bool(self.status.text()))

    def get_settings(self) -> dict:
        return {
            "vc_mlx_model": self.model.currentData(),
            "vc_mlx_previews": self.previews.isChecked(),
        }
