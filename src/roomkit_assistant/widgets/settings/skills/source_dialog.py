"""Keep a skill source private to the editor until the user confirms it."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant import skill_manager
from roomkit_assistant.widgets.settings.controls import FeedbackLabel, SettingsForm, label


class SourceDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        source: dict | None,
        duplicate: Callable[[dict], bool],
        downloads: set[str],
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("Add skill source" if source is None else "Edit skill source")
        self.setMinimumWidth(460)
        self.original = source
        self._duplicate = duplicate
        self._downloads = downloads
        self.result_source: dict = {}
        src = source or {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(16)
        layout.addWidget(label(self.windowTitle(), "settingsSectionTitle"))
        layout.addWidget(
            label(
                "Choose a folder or repository containing SKILL.md files. "
                "You can enable individual skills after adding the source.",
                "settingsHint",
            )
        )
        self.fields = QWidget()
        form = SettingsForm(self.fields)
        self.kind = QComboBox()
        self.kind.addItem("Local folder", "local")
        self.kind.addItem("Git repository", "git")
        self.kind.setCurrentIndex(1 if src.get("type") == "git" else 0)
        form.addRow("Source type", self.kind)

        self.folder = QWidget()
        row = QHBoxLayout(self.folder)
        row.setContentsMargins(0, 0, 0, 0)
        self.path = QLineEdit(src.get("path", ""))
        self.path.setPlaceholderText("Choose a skill or a collection of skills")
        self.path.setAccessibleName("Skills folder")
        row.addWidget(self.path, 1)
        self.browse = QPushButton("Browse…")
        self.browse.setAutoDefault(False)
        self.browse.clicked.connect(self._browse)
        row.addWidget(self.browse)
        self.folder_label = QLabel("Folder")
        form.addRow(self.folder_label, self.folder)
        self.url = QLineEdit(src.get("url", ""))
        self.url.setPlaceholderText("https://github.com/org/skills")
        self.url_label = QLabel("Repository URL")
        form.addRow(self.url_label, self.url)
        self.name = QLineEdit(src.get("label", ""))
        form.addRow("Name (optional)", self.name)
        layout.addWidget(self.fields)
        self.feedback = FeedbackLabel()
        layout.addWidget(self.feedback)

        actions = QHBoxLayout()
        self.update_button = QPushButton("Update source")
        self.update_button.setAutoDefault(False)
        self.update_button.clicked.connect(lambda: self._submit(update=True))
        actions.addWidget(self.update_button)
        actions.addStretch()
        self.cancel = QPushButton("Cancel")
        self.cancel.setAutoDefault(False)
        self.cancel.clicked.connect(self.reject)
        actions.addWidget(self.cancel)
        self.save = QPushButton()
        self.save.setObjectName("settingsPrimary")
        self.save.setDefault(True)
        self.save.clicked.connect(self._submit)
        actions.addWidget(self.save)
        layout.addLayout(actions)
        self.kind.currentIndexChanged.connect(self._refresh)
        self.path.textChanged.connect(self._refresh)
        self.url.textChanged.connect(self._refresh)
        self._refresh()
        (self.url if self._git else self.path).setFocus()

    @property
    def _git(self) -> bool:
        return bool(self.kind.currentData() == "git")

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose skills folder", self.path.text())
        if path:
            self.path.setText(path)
            self.save.setFocus()

    def _refresh(self) -> None:
        git = self._git
        self.folder.setVisible(not git)
        self.folder_label.setVisible(not git)
        self.url.setVisible(git)
        self.url_label.setVisible(git)
        self.feedback.set_status("")
        url = self.url.text().strip()
        self.update_button.setVisible(
            bool(git and self.original and url == self.original.get("url"))
        )
        if git:
            name = url.rstrip("/").split("/")[-1].removesuffix(".git")
        else:
            name = Path(self.path.text().strip()).name
        self.name.setPlaceholderText(name or "My skills")
        changed = not self.original or url != self.original.get("url")
        if git and changed:
            self.save.setText("Download and add" if not self.original else "Download and save")
        else:
            self.save.setText("Add source" if not self.original else "Save changes")

    def _submit(self, *, update: bool = False) -> None:
        if not self.fields.isEnabled():
            return
        url = self.url.text().strip() if self._git else ""
        path = self.path.text().strip() if not self._git else ""
        if self._git:
            if not url:
                self._error("Enter a Git repository URL.", self.url)
                return
        else:
            try:
                if not path or not Path(path).expanduser().is_dir():
                    raise ValueError
                path = str(Path(path).expanduser().resolve())
            except (OSError, RuntimeError, ValueError):
                self._error("Choose an existing folder containing skills.", self.path)
                return
        source = {
            "type": self.kind.currentData(),
            "path": path,
            "url": url,
            "label": self.name.text().strip() or self.name.placeholderText(),
        }
        if self._duplicate(source):
            self._error("This source is already in Skills.", self.url if self._git else self.path)
            return
        if self._git and (update or not self.original or url != self.original.get("url")):
            key = skill_manager.repo_dir_name(url)
            if key in self._downloads:
                self.feedback.set_status("This repository is already downloading.", "active")
                return
            self._downloads.add(key)
            self._busy(True)
            asyncio.ensure_future(self._download(source, key, update))
        else:
            self.result_source = source
            self.accept()

    def _error(self, text: str, field: QLineEdit) -> None:
        self.feedback.set_status(text, "error")
        field.setFocus()

    def _busy(self, busy: bool) -> None:
        for widget in (self.fields, self.save, self.update_button):
            widget.setEnabled(not busy)
        if busy:
            self.feedback.set_status("Downloading skills…", "active")

    async def _download(self, source: dict, key: str, update: bool) -> None:
        """Closing the editor must never add a source after the user cancels."""
        from roomkit_assistant.skill_git import clone_repo, pull_repo

        error = ""
        try:
            dest = skill_manager.get_repos_dir() / key
            if dest.exists():
                if not await pull_repo(dest):
                    raise RuntimeError("Git update failed")
            else:
                await clone_repo(source["url"])
        except Exception as exc:
            error = str(exc) or "Git download failed"
        finally:
            self._downloads.discard(key)
        if not isValid(self) or not self.isVisible():
            return
        self._busy(False)
        if error:
            self.feedback.set_status(f"Could not download skills. {error}", "error")
        elif update:
            self.feedback.set_status("Source updated.", "success")
        else:
            self.result_source = source
            self.accept()
