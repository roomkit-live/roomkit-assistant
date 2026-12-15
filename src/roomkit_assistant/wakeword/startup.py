"""Initialize PortAudio for wake listening without delaying the first window."""

from __future__ import annotations

import logging
from threading import Thread
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer, Signal, Slot

if TYPE_CHECKING:
    from roomkit_assistant.wakeword.controller import WakeWordController

logger = logging.getLogger(__name__)


def _load_audio() -> None:
    # Importing sounddevice initializes PortAudio and enumerates system devices.
    # It can block inside CoreAudio even before a microphone has been opened.
    import sounddevice as sd

    if not sd.query_devices():
        raise RuntimeError("No audio devices found. Check system audio and restart the app.")


class WakeStartup(QObject):
    _loaded = Signal(str)
    waiting_changed = Signal(bool)

    def __init__(self, wake: WakeWordController) -> None:
        super().__init__(wake)
        self._wake = wake
        self._pending: dict | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._slow)
        self._loaded.connect(self._ready)
        self._initialized = False

    def apply(self, settings: dict) -> None:
        if self._pending is not None:
            self._pending = settings
            return
        if self._initialized or not settings.get("wakeword_enabled"):
            self._wake.apply(settings)
            return
        self._pending = settings
        self.waiting_changed.emit(True)
        self._timer.start(4000)
        # A stuck system driver must not hold up the Qt executor at shutdown.
        Thread(target=self._load, name="audio-startup", daemon=True).start()

    def _load(self) -> None:
        error = ""
        try:
            _load_audio()
        except Exception as exc:
            logger.exception("Could not initialize audio for wake listening")
            error = str(exc) or type(exc).__name__
        try:
            self._loaded.emit(error)
        except RuntimeError:
            pass  # Qt already destroyed the controller.

    def _slow(self) -> None:
        self._wake.error.emit("Waiting for system audio. You can still use Chat.")

    @Slot(str)
    def _ready(self, error: str) -> None:
        self._timer.stop()
        settings, self._pending = self._pending, None
        if settings is None:
            return
        self.waiting_changed.emit(False)
        self._initialized = not error
        if error and settings.get("wakeword_enabled"):
            self._wake.error.emit(f"Wake word unavailable. {error}")
        else:
            self._wake.apply(settings)

    def close(self) -> None:
        self._timer.stop()
        self._pending = None
