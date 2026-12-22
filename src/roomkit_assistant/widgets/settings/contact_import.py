"""Inline CSV preview, kept separate from the contacts until the user imports it."""

from __future__ import annotations

import csv
from collections.abc import Callable
from pathlib import Path

from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.phone_contacts import preview_contacts_csv
from roomkit_assistant.widgets.settings.controls import FeedbackLabel, label


class ContactImportForm(QWidget):
    def __init__(self, directory: Callable[[], str]) -> None:
        super().__init__()
        self._directory = directory
        self.lines: list[str] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        heading.addWidget(label("Import contacts", "settingsRowTitle"), 1)
        self.browse = QPushButton("Choose CSV file…")
        self.browse.setAutoDefault(False)
        self.browse.clicked.connect(self._browse)
        heading.addWidget(self.browse)
        layout.addLayout(heading)
        layout.addWidget(
            label(
                "Paste one contact per line or load a UTF-8 file. The nom;tel header is optional.",
                "settingsHint",
            )
        )
        self.text = QTextEdit()
        self.text.setAcceptRichText(False)
        self.text.setTabChangesFocus(True)
        self.text.setAccessibleName("Paste contacts as nom;tel")
        self.text.setPlaceholderText("nom;tel\nMarie;+15145550123\nReception;101")
        self.text.setFixedHeight(112)
        self.text.textChanged.connect(self.refresh)
        layout.addWidget(self.text)
        self.feedback = FeedbackLabel()
        layout.addWidget(self.feedback)
        actions = QHBoxLayout()
        actions.addStretch()
        self.cancel = QPushButton("Cancel")
        self.cancel.setAutoDefault(False)
        actions.addWidget(self.cancel)
        self.confirm = QPushButton("Import")
        self.confirm.setObjectName("settingsPrimary")
        self.confirm.setAutoDefault(False)
        self.confirm.setEnabled(False)
        actions.addWidget(self.confirm)
        layout.addLayout(actions)
        self.hide()

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Import contacts", "", "CSV files (*.csv);;All files (*)"
        )
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            self._error("Could not read this file. Choose a UTF-8 CSV file.")
            return
        self.text.setPlainText(text)
        if not text.strip():
            self._error("This file is empty.")

    def _error(self, message: str) -> None:
        self.lines = []
        self.confirm.setEnabled(False)
        self.confirm.setText("Import")
        self.feedback.set_status(message, "error")

    def refresh(self) -> None:
        if self.isHidden():
            return
        try:
            result = preview_contacts_csv(self.text.toPlainText(), self._directory())
        except csv.Error:
            self._error("Check the CSV quotes and use one name and number per line.")
            return
        self.lines = result.lines
        count = len(self.lines)
        self.confirm.setEnabled(bool(count))
        self.confirm.setText(
            f"Import {count} {'contact' if count == 1 else 'contacts'}" if count else "Import"
        )
        notes = []
        if result.duplicates:
            noun = "duplicate" if result.duplicates == 1 else "duplicates"
            notes.append(f"Skipping {result.duplicates} {noun}.")
        if result.invalid:
            numbers = ", ".join(map(str, result.invalid[:6]))
            if len(result.invalid) > 6:
                numbers += "…"
            noun = "line" if len(result.invalid) == 1 else "lines"
            notes.append(f"Skipping invalid {noun} {numbers}.")
        self.feedback.set_status(" ".join(notes), "error" if result.invalid else "neutral")

    def reset(self) -> None:
        self.hide()
        self.text.clear()
        self.lines = []
