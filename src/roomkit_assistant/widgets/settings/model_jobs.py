"""Download progress owned by the application, shared by Settings instances."""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass, replace

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from roomkit_assistant import mirai_models
from roomkit_assistant.widgets.settings.mirai_store import MiraiStore
from roomkit_assistant.widgets.settings.model_library import LibraryModel

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DownloadState:
    phase: str
    percent: int = 0
    error: str = ""
    received: int = 0
    total: int = 0


@dataclass
class Transfer:
    model: LibraryModel
    state: DownloadState


class ModelDownloads(QObject):
    changed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.mirai = MiraiStore(self)
        self.transfers: dict[str, Transfer] = {}
        self.states: dict[str, DownloadState] = {}
        self.removals: dict[str, asyncio.Task] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    def start(self, model: LibraryModel) -> None:
        if model.id in self._tasks or model.id in self.removals:
            return
        loop = asyncio.get_event_loop()
        self.states[model.id] = DownloadState("resolving")
        if model.id.startswith(("gguf:", "mirai://")):
            self.transfers.pop(model.id, None)
            self.transfers[model.id] = Transfer(model, self.states[model.id])
        task = loop.create_task(self._run(model))
        self._tasks[model.id] = task
        task.add_done_callback(lambda t: self._cancelled_before_start(model.id, t))
        self._notify(model.id)

    def remove_mirai(self, model: mirai_models.Checkpoint) -> None:
        key = model.key
        if key in self._tasks or key in self.removals:
            return

        async def remove() -> None:
            try:
                await mirai_models.remove(model)
            except Exception as exc:
                self.mirai.error = f"Could not remove {model.id}. {exc}"
            else:
                self.mirai.error = ""
                self.clear(key)
                self.mirai.set_installed(key, False)
            finally:
                self.removals.pop(key, None)
                self.mirai.changed.emit()

        self.removals[key] = asyncio.get_running_loop().create_task(remove())
        self.mirai.changed.emit()

    def _cancelled_before_start(self, key: str, task: asyncio.Task) -> None:
        if task.cancelled() and self._tasks.get(key) is task:
            self._finish(key, "cancelled")

    def cancel(self, model_id: str) -> None:
        """Stop *model_id*'s download; a model that resumes keeps what arrived."""
        task = self._tasks.get(model_id)
        if task is not None:
            task.cancel()

    def clear(self, model_id: str) -> None:
        if model_id not in self._tasks:
            self.states.pop(model_id, None)
            self.transfers.pop(model_id, None)
            self._notify(model_id)

    def _finish(self, key: str, phase: str) -> None:
        self._tasks.pop(key, None)
        if phase != "error":
            self.states.pop(key, None)
        if transfer := self.transfers.get(key):
            transfer.state = replace(transfer.state, phase=phase)
            finished = [k for k in self.transfers if k not in self._tasks]
            for old in finished[:-12]:
                del self.transfers[old]
                self.states.pop(old, None)
        self._notify(key)

    def _notify(self, model_id: str) -> None:
        if model_id in self.transfers and model_id in self.states:
            self.transfers[model_id].state = self.states[model_id]
        try:
            self.changed.emit(model_id)
        except RuntimeError:
            pass  # QApplication may have been destroyed during shutdown.

    async def _run(self, model: LibraryModel) -> None:
        loop = asyncio.get_running_loop()
        owner = threading.get_ident()
        finished = False

        def show_progress(done: int, total: int) -> None:
            # A worker's final callback can arrive after its outcome, or a retry.
            if finished:
                return
            phase = "downloading" if total > 0 else "resolving"
            percent = max(0, min(int(done * 100 / total), 100)) if total > 0 else 0
            self.states[model.id] = DownloadState(phase, percent, received=done, total=total)
            self._notify(model.id)

        def progress(done: int, total: int) -> None:
            if threading.get_ident() == owner:
                show_progress(done, total)
            else:
                loop.call_soon_threadsafe(show_progress, done, total)

        outcome = "cancelled"
        try:
            await model.download(progress)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("%s download failed", model.name)
            outcome = "error"
            self.states[model.id] = replace(self.states[model.id], phase="error", error=str(exc))
        else:
            outcome = "downloaded"
            if model.id.startswith("mirai://"):
                self.mirai.set_installed(model.id, True)
        finally:
            finished = True
            self._finish(model.id, outcome)


def model_downloads() -> ModelDownloads:
    app = QApplication.instance()
    if app is None:
        raise RuntimeError("Model downloads require a QApplication")
    runner = getattr(app, "_roomkit_model_downloads", None)
    if runner is None:
        runner = ModelDownloads(app)
        app._roomkit_model_downloads = runner
    return runner
