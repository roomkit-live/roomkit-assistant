"""The small interface shared by all buttons in the assistant carousel."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QAbstractButton


class CardButton(QAbstractButton):
    """The carousel handles a side click. Only the central card can be activated."""

    activated = Signal()
    current = False
    priority = False
    color = "#c6d4ff"

    def present(self, current: bool) -> None:
        self.current = current
        self.setFocusPolicy(Qt.StrongFocus if current else Qt.NoFocus)
        self.update()
