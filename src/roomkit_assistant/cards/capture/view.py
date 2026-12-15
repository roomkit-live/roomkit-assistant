"""Show the latest capture separately from any generated or edited image."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from roomkit_assistant.cards.capture.model import Capture
from roomkit_assistant.cards.gallery.model import Gallery
from roomkit_assistant.cards.gallery.view import GalleryButton


class CaptureButton(GalleryButton):
    requested = Signal(object)
    data: Capture
    lifetime = 60

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.retake = self._key("arrow-path", "Retake photo")
        self.retake.clicked.connect(self._request)
        self._status = ""

    def display(self, data: Gallery) -> None:
        if not isinstance(data, Capture):
            raise TypeError("Expected a desktop capture")
        self._status = ""
        self.retake.setEnabled(True)
        self.header_icon = "camera" if data.photo else "photo"
        super().display(data)

    def heading(self) -> str:
        return self._status or ("Camera photo" if self.data.photo else "Screenshot")

    def present(self, current: bool) -> None:
        super().present(current)
        self.retake.setVisible(current and self.data.photo and self.pages() == 1)

    def _layout(self) -> None:
        super()._layout()
        if hasattr(self, "retake"):
            self.retake.setGeometry(self.forward.geometry())
            self.retake.setIconSize(self.forward.iconSize())
            self.retake.setStyleSheet(self.forward.styleSheet())

    def _request(self) -> None:
        if self.current and self.data.photo and self.retake.isVisible():
            self.retake.setEnabled(False)
            self._status = "Taking photo…"
            self.interacted.emit()
            self.present(True)
            self.requested.emit(self.data)

    def failed(self) -> None:
        self.retake.setEnabled(True)
        self._status = "Could not retake photo"
        self.present(self.current)
