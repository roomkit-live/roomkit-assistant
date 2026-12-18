"""Accounts are connected independently of the tools an agent may use."""

from __future__ import annotations

import asyncio
import webbrowser
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant import google_account as google
from roomkit_assistant import google_workspace as workspace
from roomkit_assistant.cleanup import app_sockets
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsChoice,
    SettingsSection,
    label,
)

_SETUP = (
    "https://console.cloud.google.com/auth/overview/personal"
    "?apis=ws%2Cwsmcp%2Ctasksmcp&clientType=desktop&isAgent=true"
)


def _button(title: str, *, primary: bool = False) -> QPushButton:
    button = QPushButton(title)
    button.setAutoDefault(False)
    if primary:
        button.setObjectName("settingsPrimary")
    return button


class AccountsPage(QWidget):
    def __init__(self, servers: list[dict]) -> None:
        super().__init__()
        self.servers = servers
        self._account_id = ""
        self._task: asyncio.Task | None = None
        self.destroyed.connect(lambda: self.cancel_pending())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(22)
        account = SettingsSection(
            "Google account",
            "Verify your email in the browser. Workspace access is optional.",
        )
        layout.addWidget(account)
        account.content.setContentsMargins(18, 16, 18, 16)
        account.content.setSpacing(12)
        self.identity = label("", "settingsRowTitle")
        self.identity.setTextFormat(Qt.PlainText)
        account.content.addWidget(self.identity)
        self.help = label(
            "Create a Desktop app client for an AI-powered agent. Download its JSON "
            "and select it here. RoomKit saves credentials in the system keyring.",
            "settingsHint",
        )
        account.content.addWidget(self.help)
        actions = QHBoxLayout()
        self.setup = _button("Google Cloud setup ↗")
        self.setup.clicked.connect(lambda: webbrowser.open(_SETUP))
        self.sign_in = _button("Connect with Google…", primary=True)
        self.sign_in.clicked.connect(self._choose_client)
        self.verify = _button("Test account")
        self.verify.clicked.connect(lambda: self._start("verify"))
        self.sign_out = _button("Disconnect")
        self.sign_out.clicked.connect(self._disconnect)
        self.cancel = _button("Cancel")
        self.cancel.clicked.connect(self.cancel_pending)
        for button in (self.setup, self.sign_in, self.verify, self.sign_out, self.cancel):
            actions.addWidget(button)
        actions.addStretch()
        account.content.addLayout(actions)
        self.status = FeedbackLabel()
        account.content.addWidget(self.status)

        self.services = SettingsSection(
            "Google Workspace",
            "Off by default. Apply access to confirm the selected permissions with Google. "
            "Only enabled services are available to your agents.",
        )
        layout.addWidget(self.services)
        self.choices: dict[str, QComboBox] = {}
        for key, service in workspace.SERVICES.items():
            choice = SettingsChoice(service.title)
            choice.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            choice.setMinimumWidth(166)
            choice.addItem("Off", None)
            choice.addItem("Read only", False)
            choice.addItem("With directory" if key == "people" else "Read and write", True)
            choice.currentIndexChanged.connect(self._changed)
            self.choices[key] = choice
            hint = {
                "people": "Profile and contacts. Directory requires an organization account.",
                "chat": "Writing requires a configured Chat app in Google Cloud.",
            }.get(key, "")
            self.services.add_row(service.title, hint, choice)
        self.controls = QWidget()
        row = QHBoxLayout(self.controls)
        row.setContentsMargins(0, 0, 0, 0)
        self.apply = _button("Apply access", primary=True)
        self.apply.clicked.connect(lambda: self._start("apply"))
        self.test = _button("Test Workspace")
        self.test.clicked.connect(lambda: self._start("test"))
        row.addWidget(self.apply)
        row.addWidget(self.test)
        row.addStretch()
        layout.addWidget(self.controls)
        self.service_status = FeedbackLabel()
        layout.addWidget(self.service_status)
        self.notice = label(
            "Tests read a small sample where possible and discard it. During conversations "
            "Workspace results can reach your AI provider. Local checks block common injected "
            "instructions but can miss attacks. Only enable access you trust.",
            "settingsHint",
        )
        layout.addWidget(self.notice)
        self._restore()
        self._render()

    def _saved(self) -> dict[str, bool]:
        return {
            workspace.service_for(s): s.get("google_extended") is True
            for s in self.servers
            if str(s.get("url")) in workspace.ENDPOINTS and s.get("transport") == "streamable_http"
        }

    def _restore(self) -> None:
        saved = self._saved()
        for key, choice in self.choices.items():
            choice.setCurrentIndex(1 + int(saved[key]) if key in saved else 0)

    def _selection(self) -> dict[str, bool]:
        return {k: c.currentIndex() == 2 for k, c in self.choices.items() if c.currentIndex()}

    def _changed(self) -> None:
        self.service_status.set_status(
            "Pending changes. Apply access to update your services."
            if self._selection() != self._saved()
            else ""
        )
        self._render()

    def refresh(self) -> None:
        if self._task:
            return
        try:
            account = google.current()
        except google.GoogleError as exc:
            self.status.set_status(str(exc), "error")
            return
        self._account_id = account.id if account else ""
        self.identity.setText(account.email if account else "Not connected")
        self._render()

    def _render(self) -> None:
        connected = bool(self._account_id)
        pending = self._task is not None
        self.cancel.setVisible(pending)
        for widget in (self.setup, self.help, self.sign_in):
            widget.setVisible(not connected and not pending)
        for widget in (self.sign_out, self.verify):
            widget.setVisible(connected and not pending)
        self.services.setVisible(connected)
        self.services.setEnabled(not pending)
        self.controls.setVisible(connected)
        self.notice.setVisible(connected)
        self.test.setEnabled(
            not pending and bool(self.servers) and self._saved() == self._selection()
        )
        self.apply.setEnabled(not pending and bool(self.servers or self._selection()))

    def _choose_client(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Google Desktop app credentials", "", "JSON (*.json)"
        )
        if path:
            self._start("connect", Path(path))

    def _disconnect(self) -> None:
        try:
            google.disconnect()
        except google.GoogleError as exc:
            self.status.set_status(str(exc), "error")
            return
        self.servers.clear()
        self._restore()
        self.service_status.set_status("")
        self.status.set_status(
            "Disconnected on this device. Manage grants in your Google Account."
        )
        self.refresh()

    def cancel_pending(self) -> None:
        if self._task:
            self._task.cancel()

    def _start(self, action: str, path: Path | None = None) -> None:
        if self._task:
            return
        feedback = self.service_status if action in ("apply", "test") else self.status
        feedback.set_status(
            "Waiting for Google in your browser…"
            if action in ("connect", "apply")
            else "Testing…",
            "active",
        )
        task = asyncio.ensure_future(self._run(action, path, self._selection()))
        self._task = task
        self._render()

        def finished(done: asyncio.Future) -> None:
            if not isValid(self):
                return
            self._task = None
            try:
                message = done.result()
            except asyncio.CancelledError:
                feedback.set_status("Cancelled.")
            except google.GoogleError as exc:
                feedback.set_status(str(exc), "error")
            except Exception:
                feedback.set_status("Could not complete the Google request. Try again.", "error")
            else:
                feedback.set_status(message, "success")
            self.refresh()

        task.add_done_callback(finished)

    async def _run(self, action: str, path: Path | None, selection: dict[str, bool]) -> str:
        async with app_sockets():
            if path is not None:
                await google.connect(google.DesktopClient.load(path))
                self.servers.clear()
                self._restore()
                return "Identity verified. No Workspace permissions requested."
            if action == "verify":
                email = await google.verify(self._account_id)
                return f"Verified by Google · {email}"
            if action == "test":
                from roomkit_assistant.workspace_client import test_services

                return await test_services(self.servers)
            account = google.current()
            if not account or account.id != self._account_id:
                raise google.GoogleError("Reconnect your Google account first.")
            await google.connect(
                account.client, scopes=workspace.requested_scopes(selection), account_id=account.id
            )
            self.servers[:] = workspace.servers(account.id, selection)
            self.status.set_status("")
            return "Workspace access updated." if selection else "All Workspace services are off."
