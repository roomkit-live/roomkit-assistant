"""Shared Mirai inventory for Settings. No work until the source is selected."""

from __future__ import annotations

import asyncio
from dataclasses import replace

from PySide6.QtCore import QObject, Signal
from shiboken6 import isValid

from roomkit_assistant import mirai_models as mirai
from roomkit_assistant.features import unavailable_reason


class MiraiStore(QObject):
    changed = Signal()

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.models: tuple[mirai.Checkpoint, ...] = ()
        self.error = ""
        self.loading: asyncio.Task | None = None
        self._revision = 0

    def refresh(self, *, force: bool = False) -> None:
        if self.loading or (self.models and not force):
            return
        if reason := unavailable_reason("uzu"):
            self.error = reason
            self.changed.emit()
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.error = ""
        self.loading = loop.create_task(self._read())
        self.changed.emit()

    async def _read(self) -> None:
        # An installation or removal can finish during a slow registry request.
        version = self._revision
        try:
            models = await mirai.catalogue()
            if version == self._revision:
                self.models = models
        except TimeoutError:
            self.error = "Mirai did not answer in time. Try refreshing the catalogue."
        except Exception as exc:
            self.error = f"Cannot read Mirai models. {exc}"
        finally:
            self.loading = None
            if isValid(self):
                self.changed.emit()
                if version != self._revision:
                    self.refresh(force=True)

    def set_installed(self, key: str, installed: bool) -> None:
        self._revision += 1
        self.models = tuple(
            replace(m, installed=installed) if m.key == key else m for m in self.models
        )
        if isValid(self):
            self.changed.emit()
