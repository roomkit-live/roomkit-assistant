"""Accounts are connected independently of the tools an agent may use."""

from __future__ import annotations

import asyncio
import os
import webbrowser
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant import google_account as google
from roomkit_assistant import google_workspace as workspace
from roomkit_assistant import microsoft_account as microsoft
from roomkit_assistant import microsoft_graph as graph
from roomkit_assistant.account_config import SERVICES as MICROSOFT_SERVICES
from roomkit_assistant.account_config import microsoft_services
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


class _AccountPage(QWidget):
    """Shared layout, permission selectors and cancellable browser actions."""

    provider: str
    product: str
    description: str
    help_text: str
    setup_title: str
    setup_url: str
    titles: dict[str, str]
    hints: dict[str, str]
    extended_labels: dict[str, str]

    def _saved(self) -> dict[str, bool]:
        raise NotImplementedError

    def _identity(self) -> tuple[str, str]:
        raise NotImplementedError

    def _choose_client(self) -> None:
        raise NotImplementedError

    def _forget(self) -> None:
        raise NotImplementedError

    async def _run(self, action: str, path: Path | None, selection: dict[str, bool]) -> str:
        raise NotImplementedError

    def __init__(self, connections: list[dict]) -> None:
        super().__init__()
        self.connections = connections
        self._account_id = ""
        self._task: asyncio.Task | None = None
        self.destroyed.connect(lambda: self.cancel_pending())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(22)
        account = SettingsSection(f"{self.provider} account", self.description)
        layout.addWidget(account)
        account.content.setContentsMargins(18, 16, 18, 16)
        account.content.setSpacing(12)
        self.identity = label("", "settingsRowTitle")
        self.identity.setTextFormat(Qt.PlainText)
        account.content.addWidget(self.identity)
        self.help = label(self.help_text, "settingsHint")
        account.content.addWidget(self.help)
        self._add_setup_fields(account.content)
        actions = QHBoxLayout()
        self.setup = _button(self.setup_title)
        self.setup.clicked.connect(lambda: webbrowser.open(self.setup_url))
        self.sign_in = _button(f"Connect with {self.provider}…", primary=True)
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
            f"{self.provider} {self.product}",
            f"Off by default. Apply access to confirm permissions with {self.provider}. "
            "Only enabled services are available to your agents.",
        )
        layout.addWidget(self.services)
        self.choices: dict[str, QComboBox] = {}
        for key, title in self.titles.items():
            choice = SettingsChoice(title)
            choice.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            choice.setMinimumWidth(166)
            choice.addItem("Off", None)
            choice.addItem("Read only", False)
            choice.addItem(self.extended_labels.get(key, "Read and write"), True)
            choice.currentIndexChanged.connect(self._changed)
            self.choices[key] = choice
            self.services.add_row(title, self.hints.get(key, ""), choice)
        self.controls = QWidget()
        row = QHBoxLayout(self.controls)
        row.setContentsMargins(0, 0, 0, 0)
        self.apply = _button("Apply access", primary=True)
        self.apply.clicked.connect(lambda: self._start("apply"))
        self.test = _button(f"Test {self.product}")
        self.test.clicked.connect(lambda: self._start("test"))
        row.addWidget(self.apply)
        row.addWidget(self.test)
        row.addStretch()
        layout.addWidget(self.controls)
        self.service_status = FeedbackLabel()
        layout.addWidget(self.service_status)
        self.notice = label(
            "Tests read a small sample where possible and discard it. During conversations "
            "service results can reach your AI provider. Local checks block common injected "
            "instructions but can miss attacks. Only enable access you trust.",
            "settingsHint",
        )
        layout.addWidget(self.notice)
        self._restore()
        self._render()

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
            self._account_id, identity = self._identity()
        except (google.GoogleError, microsoft.MicrosoftError) as exc:
            self.status.set_status(str(exc), "error")
            return
        self.identity.setText(identity or "Not connected")
        self._render()

    def _render(self) -> None:
        connected = bool(self._account_id)
        pending = self._task is not None
        self.cancel.setVisible(pending)
        self.sign_in.setVisible(not connected and not pending)
        self._show_setup(not connected and not pending)
        for widget in (self.sign_out, self.verify):
            widget.setVisible(connected and not pending)
        self.services.setVisible(connected)
        self.services.setEnabled(not pending)
        self.controls.setVisible(connected)
        self.notice.setVisible(connected)
        self.test.setEnabled(
            not pending and bool(self.connections) and self._saved() == self._selection()
        )
        self.apply.setEnabled(not pending and bool(self.connections or self._selection()))

    def _add_setup_fields(self, layout: QVBoxLayout) -> None:
        """An optional client field, before the connection buttons."""

    def _show_setup(self, visible: bool) -> None:
        self.setup.setVisible(visible)
        self.help.setVisible(visible)

    def _disconnect(self) -> None:
        try:
            self._forget()
        except (google.GoogleError, microsoft.MicrosoftError) as exc:
            self.status.set_status(str(exc), "error")
            return
        self.connections.clear()
        self._restore()
        self.service_status.set_status("")
        self.status.set_status(
            f"Disconnected on this device. Manage grants in your {self.provider} account."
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
            f"Waiting for {self.provider} in your browser…"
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
            except (google.GoogleError, microsoft.MicrosoftError) as exc:
                feedback.set_status(str(exc), "error")
            except Exception:
                feedback.set_status(
                    f"Could not complete the {self.provider} request. Try again.", "error"
                )
            else:
                feedback.set_status(message, "success")
            self.refresh()

        task.add_done_callback(finished)


class AccountsPage(_AccountPage):
    provider = "Google"
    product = "Workspace"
    description = "Verify your email in the browser. Workspace access is optional."
    setup_title = "Google Cloud setup ↗"
    setup_url = _SETUP
    help_text = (
        "Create a Desktop app client for an AI-powered agent. Download its JSON "
        "and select it here. RoomKit saves credentials in the system keyring."
    )
    titles = {key: service.title for key, service in workspace.SERVICES.items()}
    hints = {
        "people": "Profile and contacts. Directory requires an organization account.",
        "chat": "Writing requires a configured Chat app in Google Cloud.",
    }
    extended_labels = {"people": "With directory"}

    def _identity(self) -> tuple[str, str]:
        account = google.current()
        return (account.id, account.email) if account else ("", "")

    def _forget(self) -> None:
        google.disconnect()

    def _saved(self) -> dict[str, bool]:
        return {
            workspace.service_for(s): s.get("google_extended") is True
            for s in self.connections
            if str(s.get("url")) in workspace.ENDPOINTS and s.get("transport") == "streamable_http"
        }

    def _choose_client(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Google Desktop app credentials", "", "JSON (*.json)"
        )
        if path:
            self._start("connect", Path(path))

    async def _run(self, action: str, path: Path | None, selection: dict[str, bool]) -> str:
        async with app_sockets():
            if path is not None:
                await google.connect(google.DesktopClient.load(path))
                self.connections.clear()
                self._restore()
                return "Identity verified. No Workspace permissions requested."
            if action == "verify":
                email = await google.verify(self._account_id)
                return f"Verified by Google · {email}"
            if action == "test":
                from roomkit_assistant.workspace_client import test_services

                return await test_services(self.connections)
            account = google.current()
            if not account or account.id != self._account_id:
                raise google.GoogleError("Reconnect your Google account first.")
            await google.connect(
                account.client, scopes=workspace.requested_scopes(selection), account_id=account.id
            )
            self.connections[:] = workspace.servers(account.id, selection)
            self.status.set_status("")
            return "Workspace access updated." if selection else "All Workspace services are off."


class MicrosoftPage(_AccountPage):
    provider = "Microsoft"
    product = "services"
    description = (
        "Sign in with a personal, work or school account. Only your profile and continued "
        "access are requested at sign-in."
    )
    setup_title = "Entra setup ↗"
    setup_url = "https://aka.ms/appregistrations"
    help_text = (
        "In Entra, set Supported account types to “Any Entra ID Tenant + Personal Microsoft "
        "accounts”. Under Mobile and desktop applications, add http://localhost as the redirect "
        "URI. Paste the Application (client) ID below. No client secret is needed."
    )
    titles = {key: service.title for key, service in MICROSOFT_SERVICES.items()}
    hints = {
        "calendar": "List events or create a personal event.",
        "mail": "Read messages or send a plain text email.",
        "onedrive": "List files and folders or create a folder.",
        "contacts": "Find or add a contact.",
        "todo": "Read, create, edit or delete tasks and task lists.",
    }
    extended_labels = {"mail": "Read and send"}

    def _add_setup_fields(self, layout: QVBoxLayout) -> None:
        self._default_id = os.environ.get("ROOMKIT_MICROSOFT_CLIENT_ID", "").strip()
        self.client_id = QLineEdit(self._default_id)
        self.client_id.setAccessibleName("Microsoft Application (client) ID")
        self.client_id.setPlaceholderText("Application (client) ID")
        self.client_id.setMaxLength(64)
        self.client_id.setClearButtonEnabled(True)
        self.client_id.setProperty("settingsFormField", True)
        layout.addWidget(self.client_id)

    def __init__(self, connections: list[dict]) -> None:
        super().__init__(connections)
        self.notice.setText(
            "RoomKit asks before each change or email. Tests request one item per service "
            "and discard it. During conversations your AI provider may receive Microsoft data. "
            "Only enable services you trust."
        )

    def _show_setup(self, visible: bool) -> None:
        super()._show_setup(visible and not self._default_id)
        self.client_id.setVisible(visible and not self._default_id)

    def _identity(self) -> tuple[str, str]:
        account = microsoft.current()
        return (account.id, account.label) if account else ("", "")

    def _choose_client(self) -> None:
        if not self.client_id.text().strip():
            self.status.set_status("Paste the Application (client) ID from Entra.", "error")
            self.client_id.setFocus()
            return
        self._start("connect")

    def _forget(self) -> None:
        microsoft.disconnect()

    def _saved(self) -> dict[str, bool]:
        return {
            s["service"]: s.get("write") is True
            for s in self.connections
            if s.get("service") in self.titles
        }

    async def _run(self, action: str, path: Path | None, selection: dict[str, bool]) -> str:
        async with app_sockets():
            if action == "connect":
                await microsoft.connect(self.client_id.text())
                self.connections.clear()
                self._restore()
                return "Signed in. No Microsoft services enabled."
            if action == "verify":
                label = await microsoft.verify(self._account_id)
                return f"Verified by Microsoft · {label}"
            if action == "test":
                return await graph.test_services(self.connections)
            account = microsoft.require(self._account_id)
            await microsoft.connect(
                account.client_id, scopes=graph.requested_scopes(selection), account_id=account.id
            )
            self.connections[:] = microsoft_services(account.id, selection)
            self.status.set_status("")
            return "Microsoft access updated." if selection else "All Microsoft services are off."
