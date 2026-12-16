"""Local LLMs for llama.cpp and Uzu, installed models and background transfers.

Downloads run through ``model_jobs`` (they outlive the dialog) into the
Hugging Face cache, where a session finds them (``gguf_models.resolve``).
Whether a model fits is an estimate shown as a badge: it warns, it never
refuses a download.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import weakref
from collections.abc import Callable, Coroutine
from functools import partial
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTabBar,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant import gguf_models as hub
from roomkit_assistant import mirai_models as mirai
from roomkit_assistant.providers.llamacpp import DEFAULT_CONTEXT
from roomkit_assistant.widgets.settings.choice_cards import ChoiceCards
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    StatusBadge,
    label,
)
from roomkit_assistant.widgets.settings.llm_roles import ROLES, assignments, destinations
from roomkit_assistant.widgets.settings.llm_transfers import Transfers, size_text
from roomkit_assistant.widgets.settings.model_jobs import DownloadState, model_downloads
from roomkit_assistant.widgets.settings.model_library import LibraryModel, Progress
from roomkit_assistant.widgets.settings.models_widgets import _ModelRow

logger = logging.getLogger(__name__)

_RESULTS = 20


def _installed(model: mirai.Checkpoint) -> bool:
    return model.installed


def model_id(reference: str) -> str:
    """A GGUF download's ID in ``model_jobs``."""
    return f"gguf:{reference}"


async def download_gguf(repo: str, quant: str, token: str, progress: Progress) -> None:
    """Read *repo* again (its commit, each file's SHA-256), then download
    *quant* on a worker thread.  Cancelling stops it between chunks; what
    arrived stays for the next try."""
    info = await hub.HubClient(token).repo(repo)
    file = info.quant(quant)
    if file is None:
        raise hub.HubError(f"{repo} no longer offers {quant}.")
    await _download_file(file, info.commit, token, progress)


# Both a recommendation and a search result may point to the same partial file.
# All mutations run on the Qt event loop, including cancellation cleanup.
_downloading: set[tuple[str, str]] = set()


def _transferring(model: hub.CachedModel) -> bool:
    return any(
        (model.repo.casefold(), path.resolve().name) in _downloading for path in model.files
    )


async def _download_file(file: hub.GGUFFile, commit: str, token: str, progress: Progress) -> None:
    parts = {(file.repo.casefold(), part.sha256) for part in file.parts}
    if _downloading & parts:
        raise hub.HubError("This file is already being downloaded. See Downloads.")
    _downloading.update(parts)
    try:
        await _write_file(file, commit, token, progress)
    finally:
        _downloading.difference_update(parts)


async def _write_file(file: hub.GGUFFile, commit: str, token: str, progress: Progress) -> None:
    cancelled = threading.Event()
    job = asyncio.ensure_future(
        asyncio.to_thread(
            hub.download,
            file,
            commit,
            token=token,
            progress=progress,
            cancelled=cancelled,
        )
    )
    try:
        await asyncio.shield(job)
    except asyncio.CancelledError:
        cancelled.set()
        with contextlib.suppress(Exception):
            await job
        raise


def _params(params: int) -> str:
    value = params / 1e9
    return f"{value:.1f}B".replace(".0B", "B") if value >= 1 else f"{params / 1e6:.0f}M"


def _count(value: int) -> str:
    if value >= 1_000_000:
        return f"{value / 1e6:.1f}M".replace(".0M", "M")
    return f"{value / 1e3:.0f}k" if value >= 1000 else str(value)


def _context(settings: dict) -> int:
    try:
        value = int(str(settings.get("vc_llamacpp_context", "") or "").strip())
    except ValueError:
        return DEFAULT_CONTEXT
    return value if value > 0 else DEFAULT_CONTEXT


def _params_of(reference: str) -> int:
    """A recommended model's parameter count; 0 (estimated from the file) otherwise."""
    known = hub.recommended(reference)
    return known.params if known else 0


class _HubResult(QWidget):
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
            f"{_params(model.params)} parameters" if model.params else "",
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


class LLMLibrary(QWidget):
    """The LLMs tab of Models & components."""

    use_requested = Signal(str, str, str)  # role, provider, model

    def __init__(self, settings: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        saved = str(settings.get("huggingface_token", "") or "")
        # Replaced by the panel with the Providers & keys field, unsaved edits included.
        self.token: Callable[[], str] = lambda: saved
        self._saved_token = saved
        self.machine = hub.machine()
        self.context = _context(settings)
        self._runner = model_downloads()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(20)
        self.pending: Callable[[], dict] = lambda: settings
        self.destination = ""
        self.views = QTabBar()
        self.views.setObjectName("settingsTabs")
        self.views.setExpanding(False)
        self.views.setDrawBase(False)
        for title in ("Discover", "Installed", "Downloads"):
            self.views.addTab(title)
        layout.addWidget(self.views)
        self.sources = ChoiceCards(
            [
                ("hf", "Hugging Face", "Compare GGUF files for llama.cpp.", "cube"),
                ("mirai", "Mirai", "Find chat and vision models for Uzu.", "layers"),
            ],
            "hf",
        )
        for card in self.sources.options.values():
            card.setMinimumHeight(116)
        layout.addWidget(self.sources)
        self.hardware = label(
            f"{self.machine.describe()} · GGUF memory estimates include a {self.context:,}-token "
            "context. Larger models may run slowly or fail to load.",
            "settingsHint",
        )
        layout.addWidget(self.hardware)
        self.mirai = self._runner.mirai
        self.mirai_section = SettingsSection("Mirai · Uzu")
        self.mirai_rows: dict[str, _ModelRow] = {}
        self.mirai_search = QLineEdit()
        self.mirai_search.setPlaceholderText("Search Mirai models and capabilities…")
        self.mirai_search.setAccessibleName("Search Mirai models")
        self.mirai_search.setClearButtonEnabled(True)
        self.mirai_reload = QPushButton("Refresh")
        self.mirai_reload.setAutoDefault(False)
        self.mirai_reload.clicked.connect(lambda: self.mirai.refresh(force=True))
        self.mirai_status = FeedbackLabel()
        self.mirai_status.setContentsMargins(18, 10, 18, 10)
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(18, 14, 18, 8)
        toolbar.setSpacing(8)
        toolbar.addWidget(self.mirai_search, 1)
        toolbar.addWidget(self.mirai_reload, 0, Qt.AlignRight)
        self.mirai_section.content.addLayout(toolbar)
        self.mirai_section.content.addWidget(self.mirai_status)
        self.mirai_search.textChanged.connect(self._filter_mirai)
        self.mirai.changed.connect(self._render_mirai)
        layout.addWidget(self.mirai_section)

        self.recommended = SettingsSection(
            "Recommended",
            "Checked for conversation and tool calls, smallest first. Q4_K_M keeps most "
            "of a model's quality at about a third of its size.",
        )
        self.rows: dict[str, _ModelRow] = {}
        for rec in hub.RECOMMENDED:
            model = self._library_model(
                rec.reference,
                rec.name,
                f"{rec.note} · {_params(rec.params)} parameters · {rec.quant}",
                hub.gb(rec.size),
            )
            self._add_row(self.recommended, model, self.fit(rec.size, rec.params))

        self.search_section = SettingsSection(
            "Search Hugging Face",
            "Models llama.cpp runs, most downloaded first. Anyone can publish there: a "
            "model may not call tools well, or may need a newer llama.cpp than roomkit's.",
        )
        box = QWidget()
        form = QVBoxLayout(box)
        form.setContentsMargins(18, 16, 18, 16)
        form.setSpacing(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search models (qwen, llama, gemma, mistral…)")
        self.search.setAccessibleName("Search Hugging Face models")
        self.search.setClearButtonEnabled(True)
        form.addWidget(self.search)
        self.fits_only = QCheckBox("Only models this computer can run")
        self.fits_only.setChecked(True)
        form.addWidget(self.fits_only)
        self.status = FeedbackLabel()
        form.addWidget(self.status)
        self.search_section.content.addWidget(box)
        self.results: list[_HubResult] = []
        layout.addWidget(self.search_section)
        layout.addWidget(self.recommended)

        self.local = SettingsSection(
            "Hugging Face · llama.cpp",
            f"GGUF models in the Hugging Face cache ({hub.hub_cache()}), including those "
            "llama.cpp downloaded on its own.",
        )
        self.local_empty = label("No GGUF model downloaded yet.", "settingsHint")
        self.local_empty.setContentsMargins(18, 16, 18, 16)
        self.local.content.addWidget(self.local_empty)
        self.local_rows: dict[str, _ModelRow] = {}
        self._local_paths: dict[str, str] = {}
        layout.addWidget(self.local)

        self.transfers = Transfers()
        layout.addWidget(self.transfers)
        self._seq = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self.search_now)
        self.search.textChanged.connect(lambda _text: self._timer.start())
        self.fits_only.toggled.connect(lambda _checked: self._timer.start())
        self._runner.changed.connect(self._download_changed)
        self.views.currentChanged.connect(self._view_changed)
        self.sources.value_changed.connect(self._view_changed)
        self._render_mirai()
        self._view_changed()
        self.refresh()

    def browse(self, source: str, role: str = "") -> None:
        self.destination = role
        self.sources.set_value(source)
        self.views.setCurrentIndex(0)
        self._view_changed()

    def _view_changed(self) -> None:
        view = self.views.currentIndex()
        hf = view == 0 and self.sources.value() == "hf"
        self.sources.setVisible(view == 0)
        self.hardware.setVisible(hf)
        self.search_section.setVisible(hf)
        self.recommended.setVisible(hf and not self.search.text().strip())
        self.local.setVisible(view == 1)
        self.transfers.setVisible(view == 2)
        self.mirai_section.setVisible(view == 1 or (view == 0 and not hf))
        self.mirai_search.setVisible(view == 0)
        self.mirai_reload.setText("Refresh" if view == 0 else "Refresh Mirai")
        self._filter_mirai()
        if view == 1:
            self._rebuild_local()
        if not self.mirai_section.isHidden():
            self.mirai.refresh()
        if view == 1:
            self._show_roles()

    def _use_menu(self, button: QPushButton, provider: str, reference: Callable[[], str]) -> None:
        menu = QMenu(button)
        button.setMenu(menu)

        def use(role: str) -> None:
            value = reference()
            if provider == "llamacpp":
                model = hub.cached(value)
                if not model:
                    self.views.setCurrentIndex(1)
                    return
                value = str(model.path)
            self.use_requested.emit(role, provider, value)

        for role, title in ROLES.items():
            entry = menu.addAction(title)
            entry.triggered.connect(lambda checked=False, r=role: use(r))

        def show_destination() -> None:
            titles = destinations(self.pending(), provider)
            for role, action in zip(ROLES, menu.actions(), strict=True):
                action.setText(titles[role])
                font = action.font()
                font.setBold(role == self.destination)
                action.setFont(font)

        menu.aboutToShow.connect(show_destination)

    def _show_roles(self) -> None:
        selected = assignments(self.pending())
        for row in (*self.local_rows.values(), *self.mirai_rows.values()):
            if row.phase != "downloaded":
                continue
            if row.model.id.startswith("mirai://"):
                roles = selected.get(("uzu", row.model.name), [])
            else:
                roles = selected.get(("llamacpp", self._local_paths[row.model.id]), [])
            row.roles.setText("Used for " + ", ".join(roles))
            row.roles.setVisible(bool(roles))

    def _confirm(self, title: str, provider: str, reference: str) -> bool:
        from roomkit_assistant.providers import llamacpp, uzu

        key = provider, reference
        roles = assignments(self.pending()).get(key, [])
        for role in assignments(self._settings).get(key, []):
            if role not in roles:
                roles.append(role)
        if roles:
            QMessageBox.information(
                self,
                "Model selected",
                f"Choose another model for {', '.join(roles)} and save Settings before "
                f"removing {title}.",
            )
            return False
        engine = uzu if provider == "uzu" else llamacpp
        if engine.in_use(reference):
            QMessageBox.information(
                self,
                "Model in use",
                "This model is still loaded. Close its sessions and try again.",
            )
            return False
        return bool(
            QMessageBox.question(
                self,
                "Delete model files?",
                f"Remove {title} from the shared cache? Other applications using it will "
                "also need to download it again.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    @Slot()
    def _render_mirai(self) -> None:
        for row in self.mirai_rows.values():
            row.hide()
            row.deleteLater()
        self.mirai_rows.clear()
        for model in self.mirai.models:
            item = LibraryModel(
                model.key,
                model.id,
                model.detail,
                size_text(model.size),
                partial(_installed, model),
                partial(mirai.install, model),
                None,
                cancellable=True,
            )
            row = _ModelRow(item)
            self._use_menu(row.use_btn, "uzu", partial(str, model.id))
            row.action_btn.clicked.connect(lambda checked=False, m=item: self._runner.start(m))
            row.cancel_btn.clicked.connect(
                lambda checked=False, k=model.key: self._runner.cancel(k)
            )
            row.delete_btn.clicked.connect(lambda checked=False, m=model: self._remove_mirai(m))
            row.refresh(self._runner.states.get(model.key))
            if model.key in self._runner.removals:
                row.setEnabled(False)
                row.status_label.set_status("Removing…", "active")
            self.mirai_rows[model.key] = row
            self.mirai_section.content.addWidget(row)
        self._filter_mirai()
        self._show_roles()

    def _remove_mirai(self, model: mirai.Checkpoint) -> None:
        if self._confirm(model.id, "uzu", model.id):
            self._runner.remove_mirai(model)

    def _filter_mirai(self) -> None:
        installed = self.views.currentIndex() == 1
        words = [] if installed else self.mirai_search.text().casefold().split()
        shown = 0
        for model in self.mirai.models:
            text = f"{model.id} {model.detail}".casefold()
            matches = (not installed or model.installed) and all(w in text for w in words)
            self.mirai_rows[model.key].setVisible(matches)
            shown += matches
        self.mirai_reload.setEnabled(not self.mirai.loading)
        if self.mirai.error:
            self.mirai_status.set_status(self.mirai.error, "error")
        elif self.mirai.loading:
            self.mirai_status.set_status("Reading Mirai catalogue…", "active")
        elif not shown:
            self.mirai_status.set_status(
                "No Mirai model installed." if installed else "No matching Mirai models."
            )
        else:
            unit = "model" if shown == 1 else "models"
            self.mirai_status.set_status(f"{shown} {unit} · {self.machine.describe()}")

    # --- shared ---------------------------------------------------------

    def fit(self, size: int, params: int) -> str:
        return hub.fit(size, params, self.context, self.machine)

    def state(self, reference: str) -> DownloadState | None:
        return self._runner.states.get(model_id(reference))

    def _token_now(self) -> str:
        try:
            return self.token()
        except RuntimeError:  # the Providers field went with the dialog
            return self._saved_token

    def _library_model(
        self, reference: str, name: str, detail: str, size: str, file: hub.GGUFFile | None = None
    ) -> LibraryModel:
        repo, _, quant = reference.partition(":")
        page = weakref.ref(self)

        async def download(progress: Progress) -> None:
            from roomkit_assistant.settings import load_setting

            owner = page()
            token = (
                owner._token_now()
                if owner and isValid(owner)
                else str(load_setting("huggingface_token") or "")
            )
            if file and file.revision:
                await _download_file(file, file.revision, token, progress)
            else:
                await download_gguf(repo, quant, token, progress)

        def delete() -> None:
            model = hub.cached(reference)
            if model is not None:
                hub.delete(model)

        return LibraryModel(
            model_id(reference),
            name,
            detail,
            size,
            lambda: hub.cached(reference) is not None,
            download,
            delete,
            cancellable=True,
        )

    def _add_row(
        self, section: SettingsSection, model: LibraryModel, verdict: str, *, local: bool = False
    ) -> _ModelRow:
        row = _ModelRow(model, badge=hub.FIT_LABELS[verdict])
        reference = self._local_paths[model.id] if local else model.id.removeprefix("gguf:")
        self._use_menu(row.use_btn, "llamacpp", lambda: reference)
        row.action_btn.clicked.connect(lambda _checked=False, m=model: self._runner.start(m))
        row.cancel_btn.clicked.connect(lambda _checked=False, m=model: self._runner.cancel(m.id))
        row.delete_btn.clicked.connect(lambda: self._delete(model, reference))
        section.content.addWidget(row)
        rows = self.local_rows if local else self.rows
        rows[model.id] = row
        row.refresh(self._runner.states.get(model.id))
        return row

    def _delete(self, model: LibraryModel, reference: str) -> None:
        state = self._runner.states.get(model.id)
        if state and state.phase in {"resolving", "downloading"}:
            return
        cached = hub.cached(reference)
        if not cached:
            self.refresh()
            return
        if _transferring(cached):
            QMessageBox.information(
                self, "Download in progress", "Wait for this transfer to finish."
            )
            return
        if not self._confirm(model.name, "llamacpp", str(cached.path)):
            return
        try:
            hub.delete(cached)
        except OSError as exc:
            row = self.rows.get(model.id) or self.local_rows.get(model.id)
            if row is not None:
                row.error.setText(f"Could not delete files: {exc}")
                row.error.show()
            return
        self._runner.clear(model.id)
        path_id = model_id(str(cached.path))
        if path_id != model.id:
            self._runner.clear(path_id)

    def download(self, quant: hub.GGUFFile | None, model: hub.HubModel) -> None:
        if quant is None:
            return
        name = f"{model.repo.rsplit('/', 1)[-1]} · {quant.quant}"
        self._runner.start(
            self._library_model(quant.reference, name, model.repo, hub.gb(quant.size), quant)
        )

    def cancel(self, quant: hub.GGUFFile | None) -> None:
        if quant is not None:
            self._runner.cancel(model_id(quant.reference))

    def refresh(self) -> None:
        for key, row in self.rows.items():
            row.refresh(self._runner.states.get(key))
            if row.phase == "available" and hub.ambiguous(key.removeprefix("gguf:")):
                row.action_btn.hide()
                row.status_label.set_status("Choose a file in Installed", "neutral")
        for result in self.results:
            result.refresh()
        self._rebuild_local()
        self._show_roles()
        self._download_changed("")

    @Slot(str)
    def _download_changed(self, key: str) -> None:
        active = sum(
            t.state.phase in {"resolving", "downloading"} for t in self._runner.transfers.values()
        )
        self.views.setTabText(2, f"Downloads ({active})" if active else "Downloads")
        if key in self.mirai_rows:
            self.mirai_rows[key].refresh(self._runner.states.get(key))
        if not key.startswith("gguf:"):
            return
        state = self._runner.states.get(key)
        if key in self.rows:
            self.rows[key].refresh(state)
        if key in self.local_rows:
            self.local_rows[key].refresh(state)
        for result in self.results:
            quant = result.selected()
            if quant is not None and model_id(quant.reference) == key:
                result.refresh()
        if state is None or state.phase == "error":
            self.refresh()

    # --- on this computer ------------------------------------------------

    def _rebuild_local(self) -> None:
        """List the cache again; rows change only when what is there does."""
        models = hub.cached_models()
        paths = {model_id(m.reference): str(m.path) for m in models}
        if paths == self._local_paths:
            return
        self._local_paths = paths
        for row in self.local_rows.values():
            row.hide()
            row.deleteLater()
        self.local_rows.clear()
        for cached in models:
            revision, *parts = cached.path.relative_to(
                hub.repo_dir(cached.repo) / "snapshots"
            ).parts
            detail = f"{cached.repo} · {cached.quant} · {revision[:8]}"
            if cached.ambiguous:
                detail += " · " + "/".join(parts)
            model = LibraryModel(
                model_id(cached.reference),
                cached.name,
                detail,
                hub.gb(cached.size),
                lambda: True,
                _nothing,
                partial(hub.delete, cached),
            )
            verdict = self.fit(cached.size, _params_of(cached.reference))
            self._add_row(self.local, model, verdict, local=True)
        self.local_empty.setVisible(not models)

    # --- search ------------------------------------------------------------

    def search_now(self) -> None:
        self._timer.stop()
        self.recommended.setVisible(
            not self.search.text().strip() and not self.search_section.isHidden()
        )
        self._seq += 1
        if not self.search.text().strip():
            self._render([])
            self.status.set_status("")
            return
        fits_only = self.fits_only.isChecked()
        max_params = hub.max_params(self.machine, self.context) if fits_only else 0
        if _schedule(self.run_search(self.search.text().strip(), max_params, self._seq)):
            self.status.set_status("Searching Hugging Face…", "active")

    async def run_search(self, query: str, max_params: int, seq: int) -> None:
        try:
            models = await hub.HubClient(self._token_now()).search(
                query, max_params=max_params, limit=_RESULTS
            )
        except Exception as exc:
            if not isinstance(exc, hub.HubError):
                logger.exception("Hugging Face search failed")
            if self._latest(seq):
                self.status.set_status(f"Search failed: {exc}", "error")
            return
        if not self._latest(seq):
            return
        self._render(models)
        if models:
            self.status.set_status(f"{len(models)} most downloaded models", "neutral")
        else:
            self.status.set_status(
                "No model found. Try another name"
                + (", or turn off “Only models this computer can run”." if max_params else "."),
                "neutral",
            )

    def _latest(self, seq: int) -> bool:
        """Whether search *seq* may still update the tab: answers arrive out of
        order, and none may touch the tab once Settings has closed."""
        return isValid(self) and seq == self._seq

    def _render(self, models: list[hub.HubModel]) -> None:
        for result in self.results:
            result.hide()
            result.deleteLater()
        self.results = []
        for model in models:
            result = _HubResult(model, self)
            self.search_section.content.addWidget(result)
            self.results.append(result)

    def load_sizes(self, result: _HubResult) -> None:
        if _schedule(self.read_sizes(result)):
            result.sizes_btn.setEnabled(False)
            result.sizes_btn.setText("Reading…")

    async def read_sizes(self, result: _HubResult) -> None:
        try:
            info = await hub.HubClient(self._token_now()).repo(result.model.repo)
        except Exception as exc:
            if not isinstance(exc, hub.HubError):
                logger.exception("Reading %s failed", result.model.repo)
            if isValid(result):
                result.sizes_btn.setEnabled(True)
                result.sizes_btn.setText("Show sizes")
                result.show_error(str(exc))
            return
        if isValid(result):
            result.set_info(info)


def _schedule(coro: Coroutine[Any, Any, None]) -> bool:
    """Run *coro* on the app's loop; False, and nothing started, without one
    (a test, or the app closing)."""
    try:
        asyncio.get_running_loop().create_task(coro)  # qasync's, in the app
    except RuntimeError:
        coro.close()
        return False
    return True


async def _nothing(_progress: Progress) -> None:
    """A model already on disk has nothing to download."""
