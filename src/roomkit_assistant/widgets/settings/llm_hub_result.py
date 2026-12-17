"""A Hugging Face result and its selectable quantizations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import gguf_models as hub
from roomkit_assistant.widgets.settings.controls import (
    StatusBadge,
    label,
)

if TYPE_CHECKING:
    from roomkit_assistant.widgets.settings.llm_library_page import LLMLibrary


def parameter_count(params: int) -> str:
    value = params / 1e9
    return f"{value:.1f}B".replace(".0B", "B") if value >= 1 else f"{params / 1e6:.0f}M"


def _count(value: int) -> str:
    if value >= 1_000_000:
        return f"{value / 1e6:.1f}M".replace(".0M", "M")
    return f"{value / 1e3:.0f}k" if value >= 1000 else str(value)


class HubResult(QWidget):
    """A search result: the repository, then its sizes once asked for."""

    def __init__(self, model: hub.HubModel, page: LLMLibrary) -> None:
        super().__init__()
        self.setObjectName("settingsLibraryItem")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAccessibleName(model.repo)
        self.model = model
        self.info: hub.RepoInfo | None = None
        self._page = page
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(8)
        layout.addWidget(label(model.repo, "settingsRowTitle"))
        facts = [
            f"{parameter_count(model.params)} parameters" if model.params else "",
            f"{_count(model.downloads)} downloads",
            "tool calls" if model.tools else "no tool calls declared",
            "gated: needs an access token" if model.gated else "",
        ]
        layout.addWidget(label(" · ".join(f for f in facts if f), "settingsHint"))
        actions = QHBoxLayout()
        self.quants = QComboBox()
        self.quants.setAccessibleName(f"Size of {model.repo}")
        self.quants.hide()
        self.quants.currentIndexChanged.connect(lambda _i: self.refresh())
        actions.addWidget(self.quants)
        self.badge = StatusBadge()
        self.badge.hide()
        actions.addWidget(self.badge)
        actions.addStretch(1)
        self.use_btn = QPushButton("Use for…")
        self.use_btn.hide()
        page._use_menu(self.use_btn, "llamacpp", self._reference)
        self.sizes_btn = QPushButton("Show sizes")
        self.download_btn = QPushButton("Download")
        self.cancel_btn = QPushButton("Cancel")
        for button, verb in (
            (self.use_btn, "Use"),
            (self.sizes_btn, "Show the sizes of"),
            (self.download_btn, "Download"),
            (self.cancel_btn, "Cancel the download of"),
        ):
            button.setAutoDefault(False)
            button.setCursor(Qt.PointingHandCursor)
            button.setAccessibleName(f"{verb} {model.repo}")
            actions.addWidget(button)
        self.download_btn.hide()
        self.cancel_btn.hide()
        layout.addLayout(actions)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("settingsDownloadProgress")
        self.progress_bar.setFixedHeight(6)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)
        self.error = label("", "settingsError")
        self.error.setTextFormat(Qt.PlainText)
        self.error.hide()
        layout.addWidget(self.error)
        self.sizes_btn.clicked.connect(lambda: page.load_sizes(self))
        self.download_btn.clicked.connect(lambda: page.download(self.selected(), self.model))
        self.cancel_btn.clicked.connect(lambda: page.cancel(self.selected()))

    def _reference(self) -> str:
        quant = self.selected()
        return quant.reference if quant else ""

    def selected(self) -> hub.GGUFFile | None:
        if self.info is None or self.quants.currentIndex() < 0:
            return None
        return self.info.quants[self.quants.currentIndex()]

    def show_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.setVisible(bool(text))

    def set_info(self, info: hub.RepoInfo) -> None:
        """List *info*'s sizes, the best one for this computer selected."""
        self.info = info
        self.sizes_btn.hide()
        if not info.quants:
            self.show_error("This repository lists no GGUF file roomkit assistant can check.")
            return
        page = self._page
        self.quants.blockSignals(True)
        for quant in info.quants:
            verdict = page.fit(quant.size, self.model.params)
            title = quant.quant
            if sum(q.quant.casefold() == title.casefold() for q in info.quants) > 1:
                title = quant.parts[0].name
            elif title == "Q4_K_M":
                title = "Balanced · Q4_K_M"
            self.quants.addItem(f"{title} · {hub.gb(quant.size)}")
            self.quants.setItemData(
                self.quants.count() - 1, hub.FIT_LABELS[verdict][0], Qt.ToolTipRole
            )
        self.quants.setCurrentIndex(self._best(info))
        self.quants.blockSignals(False)
        self.quants.show()
        self.refresh()

    def _best(self, info: hub.RepoInfo) -> int:
        """Q4_K_M when it is not too big; else the largest that runs well; else the smallest."""
        verdicts = [self._page.fit(q.size, self.model.params) for q in info.quants]
        for i, quant in enumerate(info.quants):
            if quant.quant.upper() == hub.DEFAULT_QUANT and verdicts[i] != hub.TOO_BIG:
                return i
        fitting = [i for i, verdict in enumerate(verdicts) if verdict == hub.FITS]
        return fitting[-1] if fitting else 0

    def refresh(self) -> None:
        quant = self.selected()
        if quant is None:
            return
        state = self._page.state(quant.reference)
        phase = state.phase if state else ""
        active = phase in {"resolving", "downloading"}
        downloaded = not active and hub.cached(quant.reference) is not None
        self.badge.set_status(
            *(
                ("Downloaded", "success")
                if downloaded
                else hub.FIT_LABELS[self._page.fit(quant.size, self.model.params)]
            )
        )
        self.badge.show()
        self.use_btn.setVisible(downloaded)
        self.download_btn.setVisible(not active and not downloaded)
        self.download_btn.setText("Retry download" if phase == "error" else "Download")
        self.cancel_btn.setVisible(active)
        self.quants.setEnabled(not active)
        self.progress_bar.setVisible(active)
        self.progress_bar.setRange(0, 0 if phase == "resolving" else 100)
        self.progress_bar.setValue(state.percent if state else 0)
        self.show_error(state.error if state else "")
