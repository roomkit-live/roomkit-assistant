"""MCP server configuration, with explicit list actions and optional connection details."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from roomkit_assistant.google_account import GoogleError
from roomkit_assistant.google_workspace import ENDPOINTS
from roomkit_assistant.mcp_bundle import BundleError
from roomkit_assistant.mcp_bundle_install import Preview, uninstall_bundle
from roomkit_assistant.mcp_config import (
    DEFAULT_CALL_TIMEOUT,
    MAX_CALL_TIMEOUT,
    call_timeout,
    invalid_header_lines,
    is_blank_mcp_server,
    mcp_server_problem,
    parse_mcp_servers,
    server_enabled,
    uses_instructions,
    uses_skills,
    validate_mcp_http_url,
)
from roomkit_assistant.mcp_http_auth import (
    MCP_AUTH_MODES,
    HTTPAuthentication,
    separate_authorization,
)
from roomkit_assistant.widgets.settings.catalog_controls import CatalogNotice
from roomkit_assistant.widgets.settings.controls import (
    AdvancedSection,
    FeedbackLabel,
    SettingsForm,
    SettingsSection,
    SettingsTabs,
    SettingsToggle,
    label,
    navigation_link,
)
from roomkit_assistant.widgets.settings.integration_controls import (
    DetailStack,
    IntegrationCatalog,
)
from roomkit_assistant.widgets.settings.mcp_bundles import BundleImport, BundleSettings
from roomkit_assistant.widgets.settings.mcp_discover import DiscoverServers

MCP_TRANSPORTS = [
    ("Local process (stdio)", "stdio"),
    ("Server-sent events (SSE)", "sse"),
    ("Streamable HTTP", "streamable_http"),
]


class _MCPPage(QWidget):
    def __init__(self, settings: dict, parent=None) -> None:
        super().__init__(parent)
        servers = parse_mcp_servers(settings.get("mcp_servers", "[]"))
        # Accounts edits these in place. The profile editor and save-on-close
        # both read this page's full list of configured servers.
        self.google_servers = [s for s in servers if s.get("auth") == "google"]
        self._servers = [s for s in servers if s.get("auth") != "google"]
        self._editing_row = -1
        self._oauth_pending: set[str] = set()
        self._oauth_outcomes: dict[tuple[str, str], tuple[str, bool]] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(24)
        self._stack = DetailStack()
        layout.addWidget(self._stack)
        self.install_button = QPushButton("Install bundle…")
        self.install_button.setAutoDefault(False)
        self.install_button.clicked.connect(self._choose_bundle)
        self.catalog = IntegrationCatalog(
            "Connected tools",
            "MCP servers expose tools your assistant can use.",
            "+ Add server",
            "No MCP servers yet",
            "Connect a server to bring external tools into your conversations.",
            "plug",
            secondary_action=self.install_button,
        )
        self.catalog.add_requested.connect(self._add_server)
        self.catalog.edit_requested.connect(self._show_edit)
        self.catalog.remove_requested.connect(self._remove_server)
        self.discover = DiscoverServers(self._servers)
        self.discover.manage.connect(self._show_edit)
        self.discover.remote_added.connect(lambda server: self._installed(server, -1))
        self.discover.bundle_ready.connect(self._review_download)
        self.views = SettingsTabs([("My servers", self.catalog), ("Discover", self.discover)])
        self.views.current_changed.connect(self._view_changed)
        self._stack.addWidget(self.views)
        layout.addWidget(
            CatalogNotice(
                "Enabled servers connect at conversation start or during voice standby. "
                "To connect Google Workspace, open the Accounts tab.",
            )
        )
        edit_page = QWidget()
        edit_layout = QVBoxLayout(edit_page)
        edit_layout.setContentsMargins(0, 0, 0, 0)
        edit_layout.setSpacing(20)
        self.back_button = navigation_link("← Back to servers")
        self.back_button.clicked.connect(self._show_list)
        edit_layout.addWidget(self.back_button, 0, Qt.AlignLeft)
        self._edit_title = label("", "settingsSectionTitle")
        self._edit_title.setTextFormat(Qt.PlainText)
        edit_layout.addWidget(self._edit_title)
        self.bundle_settings = BundleSettings()
        self.bundle_settings.changed.connect(self._sync_to_model)
        edit_layout.addWidget(self.bundle_settings)
        enabled = SettingsSection("Availability")
        self._enabled_check = SettingsToggle("Enable server", True)
        enabled.add_row(
            "Enable server",
            "Make this server available for your next conversation.",
            self._enabled_check,
        )
        self._skills_check = SettingsToggle("Use its skills", True)
        enabled.add_row(
            "Use its skills",
            "Skills the server publishes reach the assistant, which reads one when it needs "
            "it. Before a CLI tool runs on a skill's behalf, you are asked.",
            self._skills_check,
        )
        self._instructions_check = SettingsToggle("Pass its instructions to the model", True)
        enabled.add_row(
            "Pass its instructions to the model",
            "What the server says about using its tools joins the assistant's instructions, "
            "marked as the server's text. Very long instructions are cut; the log says so.",
            self._instructions_check,
        )
        self._timeout_spin = QSpinBox()
        self._timeout_spin.setRange(1, MAX_CALL_TIMEOUT)
        self._timeout_spin.setValue(DEFAULT_CALL_TIMEOUT)
        self._timeout_spin.setSuffix(" s")
        enabled.add_row(
            "Time limit per call",
            "A tool that takes longer is stopped. Raise it for a server whose tools take "
            "minutes, such as one that controls your computer: 600 s is ten minutes.",
            self._timeout_spin,
        )
        edit_layout.addWidget(enabled)
        section = SettingsSection("Connection")
        self._connection_section = section
        section.content.setContentsMargins(18, 16, 18, 16)
        section.content.setSpacing(10)
        form = SettingsForm()
        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("e.g. Filesystem")
        form.addRow("Name", self._name_edit)
        self._transport_combo = QComboBox()
        for title, _value in MCP_TRANSPORTS:
            self._transport_combo.addItem(title)
        form.addRow("Transport", self._transport_combo)
        self._command_edit = QLineEdit()
        self._command_edit.setPlaceholderText("e.g. npx")
        self._command_label = QLabel("Command")
        form.addRow(self._command_label, self._command_edit)
        self._args_edit = QLineEdit()
        self._args_edit.setPlaceholderText("e.g. -y @modelcontextprotocol/server-filesystem /home")
        self._args_label = QLabel("Arguments")
        form.addRow(self._args_label, self._args_edit)
        self._url_edit = QLineEdit()
        self._url_edit.setPlaceholderText("e.g. https://example.com/mcp")
        self._url_label = QLabel("Server URL")
        form.addRow(self._url_label, self._url_edit)
        self._auth_combo = QComboBox()
        for title, value in MCP_AUTH_MODES:
            self._auth_combo.addItem(title, value)
        self._auth_label = QLabel("Authentication")
        form.addRow(self._auth_label, self._auth_combo)
        self._auth_credential = QLineEdit()
        self._auth_credential.setEchoMode(QLineEdit.Password)
        self._auth_credential_label = QLabel("API token")
        form.addRow(self._auth_credential_label, self._auth_credential)
        self._auth_username = QLineEdit()
        self._auth_username.setPlaceholderText("Your username")
        self._auth_username_label = QLabel("Username")
        form.addRow(self._auth_username_label, self._auth_username)
        self._auth_password = QLineEdit()
        self._auth_password.setEchoMode(QLineEdit.Password)
        self._auth_password.setPlaceholderText("Your password")
        self._auth_password_label = QLabel("Password")
        form.addRow(self._auth_password_label, self._auth_password)
        section.content.addLayout(form)
        self._auth_hint = label("", "settingsHint")
        self._auth_hint.setWordWrap(True)
        section.content.addWidget(self._auth_hint)
        self._connection_status = FeedbackLabel()
        section.content.addWidget(self._connection_status)
        edit_layout.addWidget(section)

        self._oauth_token_row_widget = QWidget()
        token_layout = QVBoxLayout(self._oauth_token_row_widget)
        token_layout.setContentsMargins(0, 0, 0, 0)
        self._oauth_status = FeedbackLabel()
        token_layout.addWidget(self._oauth_status)
        token_row = QHBoxLayout()
        self._authorize_btn = QPushButton("Authorize in browser")
        self._authorize_btn.setAutoDefault(False)
        self._authorize_btn.clicked.connect(self._on_authorize_clicked)
        token_row.addWidget(self._authorize_btn)
        self._clear_token_btn = QPushButton("Clear token")
        self._clear_token_btn.setAutoDefault(False)
        self._clear_token_btn.clicked.connect(self._on_clear_token_clicked)
        token_row.addWidget(self._clear_token_btn)
        token_row.addStretch()
        token_layout.addLayout(token_row)
        edit_layout.addWidget(self._oauth_token_row_widget)

        advanced = QWidget()
        details = SettingsForm(advanced)
        self._env_edit = QTextEdit()
        self._env_edit.setAcceptRichText(False)
        self._env_edit.setPlaceholderText("KEY=VALUE (one per line)")
        self._env_edit.setFixedHeight(90)
        self._env_label = QLabel("Environment variables")
        details.addRow(self._env_label, self._env_edit)
        self._headers_edit = QTextEdit()
        self._headers_edit.setAcceptRichText(False)
        self._headers_edit.setPlaceholderText("X-Workspace: my-workspace (one header per line)")
        self._headers_edit.setFixedHeight(72)
        self._headers_label = QLabel("Additional HTTP headers")
        details.addRow(self._headers_label, self._headers_edit)
        self._oauth_client_id = QLineEdit()
        self._oauth_client_id.setPlaceholderText("Auto-detected via dynamic registration")
        self._oauth_client_id_label = QLabel("OAuth client ID")
        details.addRow(self._oauth_client_id_label, self._oauth_client_id)
        self._oauth_client_secret = QLineEdit()
        self._oauth_client_secret.setEchoMode(QLineEdit.Password)
        self._oauth_client_secret.setPlaceholderText("Leave empty for public clients")
        self._oauth_client_secret_label = QLabel("OAuth client secret")
        details.addRow(self._oauth_client_secret_label, self._oauth_client_secret)
        self._oauth_scopes = QLineEdit()
        self._oauth_scopes.setPlaceholderText("e.g. read write")
        self._oauth_scopes_label = QLabel("OAuth scopes")
        details.addRow(self._oauth_scopes_label, self._oauth_scopes)
        self.advanced = AdvancedSection("Advanced options", advanced)
        edit_layout.addWidget(self.advanced)
        self._stack.addWidget(edit_page)
        self.bundle_import = BundleImport(self._servers)
        self.bundle_import.cancelled.connect(self._cancel_import)
        self.bundle_import.installed.connect(self._installed)
        self._stack.addWidget(self.bundle_import)
        for server in self._servers:
            self.catalog.append(*self._entry(server))
        self._transport_combo.currentIndexChanged.connect(self._on_transport_changed)
        self._auth_combo.currentIndexChanged.connect(self._on_auth_changed)
        self._enabled_check.toggled.connect(self._sync_to_model)
        self._skills_check.toggled.connect(self._sync_to_model)
        self._instructions_check.toggled.connect(self._sync_to_model)
        self._timeout_spin.valueChanged.connect(self._sync_to_model)
        for field in (
            self._name_edit,
            self._command_edit,
            self._args_edit,
            self._url_edit,
            self._auth_credential,
            self._auth_username,
            self._auth_password,
            self._oauth_client_id,
            self._oauth_client_secret,
            self._oauth_scopes,
        ):
            field.textChanged.connect(self._sync_to_model)
        self._env_edit.textChanged.connect(self._sync_to_model)
        self._headers_edit.textChanged.connect(self._on_headers_changed)

    @staticmethod
    def _entry(server: dict) -> tuple[str, str, str, str]:
        name = server.get("name") or "Unnamed server"
        detail = dict((value, title) for title, value in MCP_TRANSPORTS).get(
            server.get("transport", "stdio"), "MCP server"
        )
        address = (
            server.get("command")
            if server.get("transport", "stdio") == "stdio"
            else server.get("url")
        )
        if address:
            detail += f" · {address}"
        if isinstance(bundle := server.get("bundle"), dict):
            detail = f"MCP bundle · {bundle.get('version', '')} · {bundle.get('type', '')}"
        if not server_enabled(server):
            return name, detail, "Disabled", "neutral"
        if mcp_server_problem(server):
            return name, detail, "Needs setup", "error"
        if server.get("transport", "stdio") != "stdio":
            try:
                validate_mcp_http_url(server.get("url"))
            except ValueError:
                return name, detail, "Needs setup", "error"
        return name, detail, "Enabled", "active"

    # -- navigation ----------------------------------------------------------

    def _view_changed(self, index: int) -> None:
        if index == 1:
            self.discover.browse()
        else:
            self.discover.cancel()

    def _show_list(self) -> None:
        self._editing_row = -1
        self.bundle_import.reset()
        self.views.bar.setCurrentIndex(0)
        self._stack.setCurrentIndex(0)
        self.catalog.refresh()

    def _show_edit(self, row: int) -> None:
        if row < 0 or row >= len(self._servers):
            return
        self.views.bar.setCurrentIndex(0)
        self._editing_row = row
        srv = self._servers[row]
        if not str(srv.get("id", "") or "").strip():
            srv["id"] = uuid.uuid4().hex

        self._edit_title.setText(srv.get("name") or "New Server")
        bundled = "bundle" in srv
        self.bundle_settings.setVisible(bundled)
        self._connection_section.setVisible(not bundled)
        self.advanced.setVisible(not bundled)
        self._enabled_check.setEnabled(True)
        if bundled:
            self.bundle_settings.load(srv)

        # Block signals while populating
        for w in (
            self._enabled_check,
            self._skills_check,
            self._instructions_check,
            self._timeout_spin,
            self._name_edit,
            self._command_edit,
            self._args_edit,
            self._url_edit,
            self._env_edit,
            self._headers_edit,
            self._transport_combo,
            self._auth_combo,
            self._oauth_client_id,
            self._oauth_client_secret,
            self._oauth_scopes,
        ):
            w.blockSignals(True)

        self._enabled_check.setChecked(server_enabled(srv))
        self._skills_check.setChecked(uses_skills(srv))
        self._instructions_check.setChecked(uses_instructions(srv))
        self._timeout_spin.setValue(call_timeout(srv))
        self._name_edit.setText(srv.get("name", ""))
        self._command_edit.setText(srv.get("command", ""))
        self._args_edit.setText(srv.get("args", ""))
        self._url_edit.setText(srv.get("url", ""))
        self._env_edit.setPlainText("" if bundled else srv.get("env", ""))
        self._fill_authentication(HTTPAuthentication.from_server(srv))

        transport = srv.get("transport", "stdio")
        for i, (_label, val) in enumerate(MCP_TRANSPORTS):
            if val == transport:
                self._transport_combo.setCurrentIndex(i)
                break

        self._oauth_client_id.setText(srv.get("oauth_client_id", ""))
        self._oauth_client_secret.setText(srv.get("oauth_client_secret", ""))
        self._oauth_scopes.setText(srv.get("oauth_scopes", ""))

        for w in (
            self._enabled_check,
            self._skills_check,
            self._instructions_check,
            self._timeout_spin,
            self._name_edit,
            self._command_edit,
            self._args_edit,
            self._url_edit,
            self._env_edit,
            self._headers_edit,
            self._transport_combo,
            self._auth_combo,
            self._oauth_client_id,
            self._oauth_client_secret,
            self._oauth_scopes,
        ):
            w.blockSignals(False)

        self._update_field_visibility(transport)
        self._refresh_oauth_status(
            str(srv.get("id", "") or srv.get("name", "")), str(srv.get("url", ""))
        )
        self._stack.setCurrentIndex(1)
        self._sync_to_model()

    # -- add / remove --------------------------------------------------------

    def _review_download(self, preview: Preview, source: str) -> None:
        self._stack.setCurrentIndex(2)
        self.bundle_import.review_download(preview, source)

    def _cancel_import(self) -> None:
        self.bundle_import.reset()
        self._stack.setCurrentIndex(0)
        if self.views.bar.currentIndex() == 1:
            self.discover.browse()

    def _choose_bundle(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Install MCP bundle", str(Path.home() / "Downloads"), "MCP bundles (*.mcpb)"
        )
        if path:
            self._editing_row = -1
            self._stack.setCurrentIndex(2)
            self.bundle_import.inspect(Path(path))

    def _installed(self, server: dict, row: int) -> None:
        self.catalog.search.clear()
        if row < 0:
            row = len(self._servers)
            self._servers.append(server)
            self.catalog.append(*self._entry(server))
        else:
            self._servers[row] = server
            self.catalog.update_entry(row, *self._entry(server))
        self._show_edit(row)

    def _add_server(self) -> None:
        srv = {
            "id": uuid.uuid4().hex,
            "enabled": True,
            "skills": True,
            "instructions": True,
            "timeout": DEFAULT_CALL_TIMEOUT,
            "name": "",
            "transport": "stdio",
            "command": "",
            "args": "",
            "url": "",
            "env": "",
            "headers": "",
            "auth": "none",
            "oauth_client_id": "",
            # Empty until the user supplies their own client secret.
            "oauth_client_secret": "",  # nosec B105
            "oauth_scopes": "",
        }
        self._servers.append(srv)
        self.catalog.append(*self._entry(srv))
        self._show_edit(len(self._servers) - 1)
        self._name_edit.setFocus()

    def _remove_server(self, row: int) -> None:
        if row < 0 or row >= len(self._servers):
            return
        if "bundle" in self._servers[row]:
            answer = QMessageBox.question(
                self,
                "Remove MCP bundle?",
                "Remove the installed files and settings? Your download will be kept.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
            try:
                uninstall_bundle(self._servers[row])
            except BundleError as exc:
                QMessageBox.warning(self, "Cannot remove bundle", str(exc))
                return
        self._servers.pop(row)
        self.catalog.remove(row)
        self._show_list()

    # -- edit form -----------------------------------------------------------

    def _fill_authentication(self, auth: HTTPAuthentication) -> None:
        fields = (
            self._auth_combo,
            self._auth_credential,
            self._auth_username,
            self._auth_password,
            self._headers_edit,
        )
        blockers = [QSignalBlocker(field) for field in fields]
        try:
            self._auth_combo.setCurrentIndex(max(0, self._auth_combo.findData(auth.mode)))
            self._auth_credential.setText(auth.credential)
            self._auth_username.setText(auth.username)
            self._auth_password.setText(auth.password)
            self._headers_edit.setPlainText(auth.headers)
        finally:
            del blockers

    def _authentication(self) -> HTTPAuthentication:
        return HTTPAuthentication(
            mode=self._auth_combo.currentData(),
            credential=self._auth_credential.text(),
            username=self._auth_username.text(),
            password=self._auth_password.text(),
            headers=self._headers_edit.toPlainText(),
        )

    def _on_headers_changed(self) -> None:
        # Pasting an old Authorization line adopts its explicit authentication
        # method instead of leaving a misleading None next to credentials.
        raw = self._headers_edit.toPlainText()
        if separate_authorization(raw)[0]:
            self._fill_authentication(HTTPAuthentication.from_server({"headers": raw}))
            self._update_field_visibility(MCP_TRANSPORTS[self._transport_combo.currentIndex()][1])
        self._sync_to_model()

    def _on_transport_changed(self, _index: int) -> None:
        transport = MCP_TRANSPORTS[self._transport_combo.currentIndex()][1]
        self._update_field_visibility(transport)
        self._sync_to_model()

    def _on_auth_changed(self, _index: int) -> None:
        transport = MCP_TRANSPORTS[self._transport_combo.currentIndex()][1]
        self._update_field_visibility(transport)
        self._sync_to_model()

    def _update_field_visibility(self, transport: str) -> None:
        is_stdio = transport == "stdio"
        self._command_label.setVisible(is_stdio)
        self._command_edit.setVisible(is_stdio)
        self._args_label.setVisible(is_stdio)
        self._args_edit.setVisible(is_stdio)
        self._url_label.setVisible(not is_stdio)
        self._url_edit.setVisible(not is_stdio)
        self._env_label.setVisible(is_stdio)
        self._env_edit.setVisible(is_stdio)

        # Auth fields: only for HTTP transports
        is_http = not is_stdio
        auth = MCP_AUTH_MODES[self._auth_combo.currentIndex()][1]
        is_oauth = is_http and auth == "oauth2"

        self._auth_label.setVisible(is_http)
        self._auth_combo.setVisible(is_http)
        for widget in (self._auth_credential_label, self._auth_credential):
            widget.setVisible(is_http and auth in {"bearer", "api_key"})
        for widget in (
            self._auth_username_label,
            self._auth_username,
            self._auth_password_label,
            self._auth_password,
        ):
            widget.setVisible(is_http and auth == "basic")
        self._auth_credential_label.setText("API token" if auth == "bearer" else "API key")
        self._auth_credential.setPlaceholderText(
            "Paste your token" if auth == "bearer" else "Paste the full Authorization value"
        )
        hints = {
            "none": "No Authorization header is sent. Optional headers are in Advanced options.",
            "bearer": "The Bearer prefix is added automatically. Your token is stored securely.",
            "api_key": "Sent as the Authorization value, with no prefix. Stored securely.",
            "basic": "Your credentials are stored securely and sent using Basic authentication.",
            "oauth2": (
                "Authorize this server in your browser. "
                "roomkit assistant manages its access token."
            ),
        }
        self._auth_hint.setText(hints.get(auth, ""))
        self._auth_hint.setVisible(is_http)
        self._headers_label.setVisible(is_http)
        self._headers_edit.setVisible(is_http)
        self._oauth_client_id_label.setVisible(is_oauth)
        self._oauth_client_id.setVisible(is_oauth)
        self._oauth_client_secret_label.setVisible(is_oauth)
        self._oauth_client_secret.setVisible(is_oauth)
        self._oauth_scopes_label.setVisible(is_oauth)
        self._oauth_scopes.setVisible(is_oauth)
        self._oauth_token_row_widget.setVisible(is_oauth)

    def _sync_to_model(self) -> None:
        row = self._editing_row
        if row < 0 or row >= len(self._servers):
            return
        srv = self._servers[row]
        srv["enabled"] = self._enabled_check.isChecked()
        srv["skills"] = self._skills_check.isChecked()
        srv["instructions"] = self._instructions_check.isChecked()
        srv["timeout"] = self._timeout_spin.value()
        if "bundle" in srv:
            valid = self.bundle_settings.save(srv)
            if not valid:
                srv["enabled"] = False
                with QSignalBlocker(self._enabled_check):
                    self._enabled_check.setChecked(False)
            self._enabled_check.setEnabled(valid)
            self.catalog.update_entry(row, *self._entry(srv))
            return
        srv["name"] = self._name_edit.text().strip()
        srv["transport"] = MCP_TRANSPORTS[self._transport_combo.currentIndex()][1]
        srv["command"] = self._command_edit.text().strip()
        srv["args"] = self._args_edit.text().strip()
        srv["url"] = self._url_edit.text().strip()
        srv["env"] = self._env_edit.toPlainText()
        srv["headers"] = self._authentication().header_block()
        srv["auth"] = MCP_AUTH_MODES[self._auth_combo.currentIndex()][1]
        srv["oauth_client_id"] = self._oauth_client_id.text().strip()
        srv["oauth_client_secret"] = self._oauth_client_secret.text().strip()
        srv["oauth_scopes"] = self._oauth_scopes.text().strip()
        self.catalog.update_entry(row, *self._entry(srv))
        self._edit_title.setText(srv["name"] or "New Server")
        self._refresh_connection_status()
        self._refresh_oauth_status(str(srv["id"]), str(srv.get("url", "")))

    def _refresh_connection_status(self) -> None:
        if self._editing_row < 0:
            return
        server = self._servers[self._editing_row]
        problem = mcp_server_problem(server)
        is_http = server.get("transport") != "stdio"
        if not problem and is_http:
            try:
                validate_mcp_http_url(server.get("url"))
            except ValueError as exc:
                problem = str(exc)
        if not problem and is_http:
            problem = self._authentication().problem()
        headers = str(server.get("headers") or "") if is_http else ""
        if not problem and (ignored := invalid_header_lines(headers)):
            problem = f'{ignored} header line(s) are not "Name: value" and will not be sent'
        if problem:
            self._connection_status.set_status(f"Check connection settings: {problem}", "error")
            return
        status = "Connection will be attempted when a conversation starts."
        if headers.strip() and urlparse(str(server.get("url") or "")).scheme == "http":
            status += " Its headers travel unencrypted over http."
        self._connection_status.set_status(status, "neutral")

    # -- OAuth actions -------------------------------------------------------

    def _refresh_oauth_status(self, server_name: str, server_url: str | None = None) -> None:
        """Authorization belongs to a server identity and URL, not the visible form."""
        from roomkit_assistant.mcp_auth import has_oauth_tokens
        from roomkit_assistant.workspace_client import manual_authorized

        google = server_url in ENDPOINTS
        if self._auth_combo.currentData() == "oauth2":
            self._auth_hint.setText(
                "Use a Google Desktop client for an AI agent in Advanced options. Leave scopes "
                "empty for read access. Google will also verify your email. For one shared "
                "Google account, use Integrations → Accounts."
                if google
                else "Authorize this server in your browser. "
                "roomkit assistant manages its access token."
            )
        self._oauth_client_id.setPlaceholderText(
            "Google Desktop client ID" if google else "Auto-detected via dynamic registration"
        )
        self._oauth_client_secret.setPlaceholderText(
            "Google Desktop client secret" if google else "Leave empty for public clients"
        )
        pending = server_name in self._oauth_pending
        self._authorize_btn.setEnabled(not pending)
        self._clear_token_btn.setEnabled(not pending)
        if pending:
            self._oauth_status.set_status("Authorization in progress in your browser…", "active")
        elif outcome := self._oauth_outcomes.get((server_name, server_url or "")):
            text, ok = outcome
            self._oauth_status.set_status(text, "success" if ok else "error")
        elif server_name and (
            manual_authorized(server_name, server_url or "")
            if google
            else has_oauth_tokens(server_name, server_url)
        ):
            self._oauth_status.set_status(
                "Token stored · server connectivity not tested", "success"
            )
        else:
            self._oauth_status.set_status("Not authorized")

    def _on_authorize_clicked(self) -> None:
        server_name = self._name_edit.text().strip()
        server_id = self._current_server_id()
        if server_id in self._oauth_pending:
            return
        try:
            server_url = validate_mcp_http_url(self._url_edit.text())
        except ValueError as exc:
            self._oauth_status.set_status(str(exc), "error")
            return
        if not server_id or not server_name:
            self._oauth_status.set_status("Set server name and URL first", "error")
            return
        self._oauth_pending.add(server_id)
        self._refresh_oauth_status(server_id, server_url)
        import asyncio

        # Capture credentials before yielding: changing rows must never swap them.
        asyncio.ensure_future(
            self._run_oauth_flow(
                server_id,
                server_url,
                client_id=self._oauth_client_id.text().strip() or None,
                client_secret=self._oauth_client_secret.text().strip() or None,
                scopes=self._oauth_scopes.text().strip() or None,
            )
        )

    async def _run_oauth_flow(
        self,
        server_name: str,
        server_url: str,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        scopes: str | None = None,
    ) -> None:
        """The token can finish storing after the dialog or this editor is left."""
        self._oauth_pending.add(server_name)
        try:
            if server_url in ENDPOINTS:
                from roomkit_assistant.cleanup import app_sockets
                from roomkit_assistant.workspace_client import authorize_manual

                async with app_sockets():
                    await authorize_manual(
                        server_name, server_url, client_id or "", client_secret or "", scopes or ""
                    )
                self._oauth_outcomes[(server_name, server_url)] = (
                    "Google authorized · server connectivity not tested",
                    True,
                )
                return
            from roomkit_assistant.mcp_auth import create_oauth_provider, has_oauth_tokens

            provider, callback_server = await create_oauth_provider(
                server_url=server_url,
                server_name=server_name,
                client_id=client_id,
                client_secret=client_secret,
                scopes=scopes,
            )
            try:
                import httpx2
                from mcp.shared._httpx_utils import create_mcp_http_client

                from roomkit_assistant.cleanup import app_sockets

                # The consent itself is bounded by the callback's own wait.
                client = create_mcp_http_client(auth=provider, timeout=httpx2.Timeout(30))
                # Headers only: authorized, this GET opens the server's event
                # stream, whose body never ends.
                async with (
                    app_sockets(),
                    client,
                    client.stream(
                        "GET",
                        server_url,
                        headers={"Accept": "application/json, text/event-stream"},
                    ),
                ):
                    pass
            finally:
                await callback_server.stop()
            ok = has_oauth_tokens(server_name, server_url)
            self._oauth_outcomes[(server_name, server_url)] = (
                "Token stored · server connectivity not tested"
                if ok
                else "No OAuth token received",
                ok,
            )
        except TimeoutError:
            self._oauth_outcomes[(server_name, server_url)] = ("Authorization timed out", False)
        except GoogleError as exc:
            self._oauth_outcomes[(server_name, server_url)] = (str(exc), False)
        except Exception as exc:
            self._oauth_outcomes[(server_name, server_url)] = (
                f"Authorization failed: {exc}",
                False,
            )
        finally:
            self._oauth_pending.discard(server_name)
            if isValid(self) and self._editing_row >= 0:
                self._refresh_oauth_status(
                    self._current_server_id(), self._url_edit.text().strip()
                )

    def _on_clear_token_clicked(self) -> None:
        server_id = self._current_server_id()
        if not server_id or server_id in self._oauth_pending:
            return
        from roomkit_assistant.mcp_auth import clear_oauth_tokens

        clear_oauth_tokens(server_id)
        self._oauth_outcomes = {
            key: value for key, value in self._oauth_outcomes.items() if key[0] != server_id
        }
        self._refresh_oauth_status(server_id, self._url_edit.text().strip())

    def _current_server_id(self) -> str:
        row = self._editing_row
        if row < 0 or row >= len(self._servers):
            return ""
        srv = self._servers[row]
        server_id = str(srv.get("id", "") or "").strip()
        if not server_id:
            server_id = uuid.uuid4().hex
            srv["id"] = server_id
        return server_id

    def get_servers_json(self) -> str:
        """Return server configs as a JSON string for saving.

        An entry "Add server" made and nobody filled in is not saved: it is
        not a server, and the next session would try to launch it.
        """
        manual = [srv for srv in self._servers if not is_blank_mcp_server(srv)]
        return json.dumps(manual + self.google_servers)

    def get_settings(self) -> dict:
        """Return this page's settings slice."""
        return {
            "mcp_servers": self.get_servers_json(),
        }
