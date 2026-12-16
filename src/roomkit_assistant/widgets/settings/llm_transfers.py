"""Active and recent LLM downloads from both registries."""

from __future__ import annotations

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QProgressBar, QPushButton, QVBoxLayout, QWidget

from roomkit_assistant.widgets.settings.controls import FeedbackLabel, SettingsSection, label
from roomkit_assistant.widgets.settings.model_jobs import Transfer, model_downloads


def size_text(size: int) -> str:
    if size <= 0:
        return "Size unknown"
    if size < 1_000_000:
        return f"{size / 1000:,.0f} KB"
    if size < 1_000_000_000:
        return f"{size / 1e6:,.0f} MB"
    return f"{size / 1e9:,.2f} GB"


class _TransferRow(QWidget):
    def __init__(self, transfer: Transfer) -> None:
        super().__init__()
        self._transfer = transfer
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 15, 18, 15)
        self.source = "Mirai" if transfer.model.id.startswith("mirai://") else "Hugging Face"
        layout.addWidget(label(transfer.model.name, "settingsRowTitle"))
        line = QHBoxLayout()
        self.status = label("", "settingsHint")
        line.addWidget(self.status, 1)
        self.action = QPushButton()
        self.action.setAutoDefault(False)
        self.action.clicked.connect(self._act)
        line.addWidget(self.action)
        layout.addLayout(line)
        self.progress = QProgressBar()
        self.progress.setObjectName("settingsDownloadProgress")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setAccessibleName(f"Download progress for {transfer.model.name}")
        layout.addWidget(self.progress)
        self.error = FeedbackLabel()
        layout.addWidget(self.error)
        self.refresh(transfer)

    def _act(self) -> None:
        model = self._transfer.model
        runner = model_downloads()
        if self._transfer.state.phase in ("error", "cancelled"):
            runner.start(model)
        elif self._transfer.state.phase == "downloaded":
            runner.clear(model.id)
        else:
            runner.cancel(model.id)

    def refresh(self, transfer: Transfer) -> None:
        self._transfer = transfer
        state = transfer.state
        active = state.phase in {"resolving", "downloading"}
        self.progress.setVisible(active)
        self.progress.setRange(0, 100 if state.total else 0)
        self.progress.setValue(state.percent)
        title, action = {
            "resolving": ("Preparing…", "Cancel"),
            "downloading": (f"{state.percent}%", "Cancel"),
            "downloaded": ("Installed", "Dismiss"),
            "error": ("Failed", "Retry"),
            "cancelled": ("Cancelled", "Resume"),
        }[state.phase]
        amount = transfer.model.size
        if state.total and state.phase != "downloaded":
            received = size_text(state.received) if state.received else "0 B"
            amount = f"{received} of {size_text(state.total)}"
        self.action.setText(action)
        self.action.setAccessibleName(f"{action} {transfer.model.name}")
        self.status.setText(f"{self.source} · {title} · {amount}")
        self.error.set_status(state.error, "error")


class Transfers(SettingsSection):
    def __init__(self) -> None:
        super().__init__("Downloads", "Closing Settings keeps transfers running.")
        self.runner = model_downloads()
        self.rows: dict[str, _TransferRow] = {}
        self.empty = label("No recent model downloads.", "settingsHint")
        self.empty.setContentsMargins(18, 16, 18, 16)
        self.content.addWidget(self.empty)
        self.runner.changed.connect(self._update)
        self._update("")

    @Slot(str)
    def _update(self, key: str) -> None:
        transfers = self.runner.transfers
        for removed in self.rows.keys() - transfers.keys():
            row = self.rows.pop(removed)
            row.hide()
            row.deleteLater()
        for added in transfers.keys() - self.rows.keys():
            row = self.rows[added] = _TransferRow(transfers[added])
            self.content.insertWidget(0, row)
        self.empty.setVisible(not transfers)
        if key in self.rows:
            self.rows[key].refresh(transfers[key])
