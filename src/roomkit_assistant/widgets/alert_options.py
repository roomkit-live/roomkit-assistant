"""The owner chooses additional alert channels on this device, per schedule."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import alert_delivery
from roomkit_assistant.alert_channels import AlertStore, Channels
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.dialogs import open_dialog


class AlertOptions(QWidget):
    def __init__(self, box: QMessageBox, choices: Channels, *, agenda: bool) -> None:
        super().__init__(box)
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 8, 0, 8)
        title = QLabel("Alerts  ·  Always saved in Activity")
        font = title.font()
        font.setBold(True)
        title.setFont(font)
        body.addWidget(title)
        row = QHBoxLayout()
        self.desktop = QCheckBox("Desktop")
        self.desktop.setChecked(choices.desktop)
        self.voice = QCheckBox("Voice")
        self.voice.setEnabled(bool(alert_delivery.voice_engine()))
        self.voice.setChecked(choices.voice and self.voice.isEnabled())
        self.whatsapp = QCheckBox("WhatsApp")
        self.account, self.reason = alert_delivery.whatsapp_account()
        self.agenda = agenda
        self.relink = bool(choices.whatsapp and choices.whatsapp != self.account)
        self.whatsapp.setEnabled(bool(self.account))
        self.whatsapp.setChecked(bool(choices.whatsapp) and not self.relink)
        for toggle in (self.desktop, self.voice, self.whatsapp):
            row.addWidget(toggle)
        row.addStretch()
        body.addLayout(row)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(Qt.PlainText)
        body.addWidget(self.hint)
        self._describe()

        # Keep the standard Cancel button, key handling and nonblocking review.
        box.setOption(QMessageBox.Option.DontUseNativeDialog)
        grid = box.layout()
        buttons = box.findChild(QDialogButtonBox)
        if not isinstance(grid, QGridLayout) or buttons is None:
            raise RuntimeError("Cannot display the alert options")
        grid.removeWidget(buttons)
        grid.addWidget(self, grid.rowCount(), 1, 1, grid.columnCount() - 1)
        grid.addWidget(buttons, grid.rowCount(), 0, 1, grid.columnCount())

    def _describe(self) -> None:
        lines = [
            "Voice reads the title and value when idle outside quiet hours."
            if self.voice.isEnabled()
            else "System voice unavailable."
        ]
        if not self.account:
            lines.append(self.reason)
        else:
            if self.relink:
                lines.append("New account. Select WhatsApp to approve it.")
            content = (
                "the briefing, including calendar titles and times"
                if self.agenda
                else "results and links"
            )
            lines.append(f"Enable WhatsApp to automatically send {content} {self.reason}.")
        self.hint.setText("\n".join(lines))

    def choices(self) -> Channels:
        return Channels(
            self.desktop.isChecked(),
            self.voice.isChecked(),
            self.account if self.whatsapp.isChecked() else "",
        )


def review_options(
    box: QMessageBox, store: object, action: str, key: str, *, agenda: bool = False
) -> Callable[[], AbstractContextManager[None]]:
    """Capture the decisions only when the owner confirms this exact proposal."""
    if action not in ("create", "update") or not isinstance(store, AlertStore):
        return nullcontext
    options = AlertOptions(box, Channels(), agenda=agenda)
    return lambda: store.reviewing(key, options.choices())


class AlertButton(KeyboardButton):
    """Edit channels without rescheduling, rechecking or sending a preview."""

    def __init__(self, store: AlertStore, key: str, title: str, *, agenda: bool = False) -> None:
        super().__init__("")
        self.store, self.key, self.title, self.agenda = store, key, title, agenda
        self.clicked.connect(self._edit)
        self.setObjectName("watchAction")
        self.setCursor(Qt.PointingHandCursor)
        self.refresh()

    def refresh(self) -> None:
        try:
            label = self.store.channels(self.key).label
        except (OSError, sqlite3.Error):
            label = "Unavailable"
        self.setText(f"Alerts   ·   {label.removeprefix('Activity · ')}   ›")
        self.setAccessibleName(f"Edit alerts for {self.title}. {label}")

    def _edit(self) -> None:
        box = QMessageBox(self)
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.setWindowTitle("Alert channels")
        box.setTextFormat(Qt.PlainText)
        box.setText(self.title)
        box.setInformativeText("Changes apply to future alerts while the app is open.")
        box.setStandardButtons(QMessageBox.Save | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        try:
            original = self.store.channels(self.key)
            options = AlertOptions(box, original, agenda=self.agenda)
        except (OSError, sqlite3.Error):
            self.setText("Could not load alerts · Try again")
            box.deleteLater()
            return

        def finish() -> None:
            if box.clickedButton() is box.button(QMessageBox.Save):
                try:
                    self.store.edit_channels(
                        self.key, options.choices(), expected=original.revision
                    )
                    self.refresh()
                except (OSError, ValueError, sqlite3.Error):
                    self.setText("Could not save alerts · Try again")

        box.finished.connect(finish)
        open_dialog(box)
