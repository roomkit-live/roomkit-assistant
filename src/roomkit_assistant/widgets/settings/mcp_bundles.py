"""Review an MCP bundle before installation and edit its declared settings."""

from __future__ import annotations

import logging
import re
import shlex
from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant.mcp_bundle import BundleError, Field, Manifest, installed_manifest
from roomkit_assistant.mcp_bundle_install import (
    Preview,
    StagedBundle,
    inspect_bundle,
    stage_bundle,
    uninstall_bundle,
)
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    SettingsToggle,
    label,
    navigation_link,
)

logger = logging.getLogger(__name__)


def _plain(text: str = "", style: str = "settingsHint") -> QLabel:
    widget = label(text, style)
    widget.setTextFormat(Qt.PlainText)
    widget.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return widget


def _summary(manifest: Manifest) -> str:
    return f"Version {manifest.version}  ·  {manifest.author}  ·  {manifest.runtime_label}"


class BundleImport(QWidget):
    """Worker results are discarded when the user leaves the preview."""

    cancelled = Signal()
    installed = Signal(object, int)
    _finished = Signal(int, object)

    def __init__(self, servers: list[dict]) -> None:
        super().__init__()
        self._servers = servers
        self._request = 0
        self._origin = ""
        self._preview: Preview | None = None
        self._replace = -1
        self._finished.connect(self._completed, Qt.QueuedConnection)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        self.back = navigation_link("← Back to servers")
        self.back.clicked.connect(self.cancelled)
        layout.addWidget(self.back, 0, Qt.AlignLeft)
        self.card = SettingsSection("Review bundle")
        self.card.content.setContentsMargins(18, 16, 18, 16)
        self.card.content.setSpacing(10)
        self.title = _plain(style="settingsRowTitle")
        self.summary = _plain()
        self.description = _plain()
        self.command = _plain(style="settingsRowTitle")
        self.warning = _plain()
        self.replace_notice = _plain()
        for widget in (
            self.title,
            self.summary,
            self.description,
            self.command,
        ):
            self.card.content.addWidget(widget)
        layout.addWidget(self.card)
        layout.addWidget(self.warning)
        layout.addWidget(self.replace_notice)
        self.status = FeedbackLabel()
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.cancelled)
        self.install = QPushButton("Install bundle")
        self.install.setObjectName("settingsPrimary")
        self.install.clicked.connect(self._install)
        for button in (cancel, self.install):
            button.setAutoDefault(False)
            button.setMinimumWidth(136)
            actions.addWidget(button)
        layout.addLayout(actions)

    def reset(self) -> None:
        self._request += 1
        self._origin = ""
        self.back.setText("← Back to servers")
        self.install.setText("Install bundle")
        self._preview = None
        self._replace = -1
        self.card.hide()
        self.warning.hide()
        self.replace_notice.hide()
        self.install.setEnabled(False)

    def inspect(self, path: Path) -> None:
        self.reset()
        self.status.set_status("Checking bundle…")
        self._start(path)

    def review_download(self, preview: Preview, source: str) -> None:
        self.reset()
        self._origin = source
        self.back.setText("← Back to Discover")
        self._show_preview(preview)
        self.summary.setText(f"{self.summary.text()}\n{source} · SHA-256 matched")
        # A name in an untrusted manifest is not proof of publisher identity.
        if self._replace >= 0:
            self._preview = None
            self.install.setEnabled(False)
            self.install.setText("Install bundle")
            self.replace_notice.hide()
            self.status.set_status(
                "A bundle with this name is already installed. Review it in My servers.", "error"
            )

    def _install(self) -> None:
        if self._preview:
            self.install.setEnabled(False)
            self.status.set_status("Installing bundle…")
            self._start(self._preview)

    def _start(self, source: Path | Preview) -> None:
        self._request += 1
        request = self._request

        def work() -> None:
            result: object
            try:
                result = (
                    inspect_bundle(source) if isinstance(source, Path) else stage_bundle(source)
                )
            except BundleError as exc:
                result = str(exc)
            except Exception:
                logger.exception("Cannot process MCP bundle")
                result = "Cannot read this bundle. Check the file and try again."
            if isValid(self):
                self._finished.emit(request, result)
            elif isinstance(result, StagedBundle):
                result.temporary.cleanup()

        QThreadPool.globalInstance().start(work)

    def _completed(self, request: int, result: object) -> None:
        if request != self._request or not self.window().isVisible():
            if isinstance(result, StagedBundle):
                result.temporary.cleanup()
            return
        if isinstance(result, Preview):
            self._show_preview(result)
        elif isinstance(result, StagedBundle):
            try:
                server = result.publish()
                if self._origin:
                    server["bundle"]["source"] = self._origin
                if self._replace >= 0:
                    try:
                        uninstall_bundle(self._servers[self._replace])
                    except BundleError:
                        uninstall_bundle(server)
                        raise
            except BundleError as exc:
                self.status.set_status(str(exc), "error")
                return
            self.installed.emit(server, self._replace)
            self.reset()
        else:
            self.status.set_status(str(result), "error")

    def _show_preview(self, preview: Preview) -> None:
        self._preview = preview
        m = preview.manifest
        self.title.setText(m.name)
        self.summary.setText(_summary(m))
        # Descriptions can include arbitrary markup. Keep the text, no active links or images.
        description = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", m.description)
        self.description.setText(description[:800] + ("…" if len(description) > 800 else ""))
        self.command.setText(shlex.join([m.command, *m.args]))
        self.warning.show()
        self.warning.setText(
            "The publisher is unverified. Enable only if you trust this code to run "
            "with your account’s permissions."
            + (" uv may download Python and dependencies on first use." if m.kind == "uv" else "")
        )
        self._replace = next(
            (
                i
                for i, s in enumerate(self._servers)
                if isinstance(s.get("bundle"), dict) and s["bundle"].get("name") == m.name
            ),
            -1,
        )
        if self._replace >= 0:
            old = self._servers[self._replace]["bundle"]
            self.replace_notice.setText(
                f"Replacing version {old.get('version', '')} removes its files and settings. "
                "The new copy starts disabled."
            )
            self.install.setText("Replace bundle")
        self.replace_notice.setVisible(self._replace >= 0)
        self.card.show()
        self.install.setEnabled(True)
        try:
            m.runtime(Path())
        except BundleError as exc:
            self.status.set_status(str(exc), "error")
        else:
            runtime = "" if m.kind == "binary" else f"{m.command} found. "
            self.status.set_status(runtime + "The server will be installed disabled.")


class BundleSettings(SettingsSection):
    """A bundle owns the launch command. Only its user_config fields are editable."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__("Installed bundle")
        self.content.setContentsMargins(18, 16, 18, 16)
        self.content.setSpacing(10)
        self.summary = _plain()
        self.content.addWidget(self.summary)
        self.status = FeedbackLabel()
        self._form = QWidget()
        self.content.addWidget(self._form)
        self.content.addWidget(self.status)
        self.manifest: Manifest | None = None
        self.inputs: dict[str, QLineEdit | QPlainTextEdit | SettingsToggle] = {}

    def load(self, server: dict) -> None:
        self._form.hide()
        self.content.removeWidget(self._form)
        self._form.deleteLater()
        self.inputs.clear()
        self.manifest = None
        self.summary.clear()
        self._form = QWidget()
        self.content.insertWidget(1, self._form)
        layout = QVBoxLayout(self._form)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        try:
            m = installed_manifest(server)
            values = m.values(server)
        except BundleError as exc:
            self.status.set_status(str(exc), "error")
            return
        self.manifest = m
        origin = server["bundle"].get("source")
        self.summary.setText(
            _summary(m)
            + (f"\n{origin}" if origin else "")
            + "\n"
            + shlex.join([m.command, *m.args])
        )
        self._form.setVisible(bool(m.fields))
        for field in m.fields:
            title = _plain(field.title + (" *" if field.required else ""), "settingsRowTitle")
            layout.addWidget(title)
            value = values[field.key]
            editor: QLineEdit | QPlainTextEdit | SettingsToggle
            if field.kind == "boolean":
                editor = SettingsToggle(field.title, value == "true")
                editor.toggled.connect(self.changed)
            elif field.multiple:
                editor = QPlainTextEdit()
                editor.setFixedHeight(84)
                editor.setPlaceholderText("One path per line")
                editor.setPlainText(value)
                editor.textChanged.connect(self.changed)
            else:
                editor = QLineEdit()
                if field.sensitive:
                    editor.setEchoMode(QLineEdit.Password)
                editor.setText(value)
                editor.textChanged.connect(self.changed)
            editor.setAccessibleName(field.title)
            title.setBuddy(editor)
            self.inputs[field.key] = editor
            row = QHBoxLayout()
            row.addWidget(editor)
            if field.kind in ("file", "directory"):
                browse = QPushButton("Browse…")
                browse.setAutoDefault(False)
                browse.clicked.connect(lambda _checked=False, f=field: self._browse(f))
                row.addWidget(browse)
            layout.addLayout(row)
            if field.hint:
                layout.addWidget(_plain(field.hint))

    def _browse(self, field: Field) -> None:
        editor = self.inputs[field.key]
        if field.kind == "directory":
            paths = [QFileDialog.getExistingDirectory(self, "Choose folder")]
        elif field.multiple:
            paths, _ = QFileDialog.getOpenFileNames(self, "Choose files")
        else:
            paths = [QFileDialog.getOpenFileName(self, "Choose file")[0]]
        if paths and paths[0]:
            if isinstance(editor, QPlainTextEdit):
                editor.appendPlainText("\n".join(paths))
            elif isinstance(editor, QLineEdit):
                editor.setText(paths[0])

    def save(self, server: dict) -> bool:
        if self.manifest is None:
            return False
        values = {}
        for key, editor in self.inputs.items():
            if isinstance(editor, SettingsToggle):
                values[key] = "true" if editor.isChecked() else "false"
            elif isinstance(editor, QPlainTextEdit):
                values[key] = editor.toPlainText()
            else:
                values[key] = editor.text()
        try:
            server["env"] = self.manifest.encode(values)
            self.manifest.launch(server)
        except BundleError as exc:
            self.status.set_status(str(exc), "error")
            return False
        self.status.set_status(
            "This server can run local code when a conversation starts or voice standby connects."
            if server["enabled"]
            else "This server is disabled. Enabling it allows local code to run."
        )
        return True
