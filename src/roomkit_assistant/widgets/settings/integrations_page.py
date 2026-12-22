"""Connected accounts, communications, coding agents and event sources."""

import json

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget

from roomkit_assistant import account_config, apple_mail
from roomkit_assistant.widgets.settings.accounts_page import AccountsPage, MicrosoftPage
from roomkit_assistant.widgets.settings.acp_page import ACPPage
from roomkit_assistant.widgets.settings.apple_page import ApplePage
from roomkit_assistant.widgets.settings.communications_page import CommunicationsPage
from roomkit_assistant.widgets.settings.controls import SettingsTabs, focus_in_view, page_layout
from roomkit_assistant.widgets.settings.event_sources_page import EventSourcesPage
from roomkit_assistant.widgets.settings.integration_controls import DetailStack
from roomkit_assistant.widgets.settings.tools_skills_page import ToolsSkillsPage

INTEGRATION_TABS = {"accounts": 0, "communications": 1, "acp": 2, "events": 3}


class IntegrationsPage(QWidget):
    navigate_requested = Signal(str)

    def __init__(
        self, settings: dict, parent=None, *, catalog: ToolsSkillsPage | None = None
    ) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self._stack = DetailStack()
        root.addWidget(self._stack)
        overview = QWidget()
        self._stack.addWidget(overview)
        layout = page_layout(
            overview,
            "Integrations",
            "Connect accounts, manage communications and set up agents and event sources.",
        )
        settings = account_config.migrate(settings)
        # The panel owns one catalogue. Standalone integrations editors own theirs.
        self._own_catalog = catalog is None
        self.catalog = catalog or ToolsSkillsPage(settings, self)
        if self._own_catalog:
            self.catalog.hide()
        self.mcp = self.catalog.mcp
        self.tools = self.catalog.tools
        self.accounts = AccountsPage(self.mcp.google_servers)
        services = account_config.entries(settings.get(account_config.SETTING))
        self._microsoft = [s for s in services if s.get("provider") == "microsoft"]
        self._apple = [s for s in services if s.get("provider") == "apple"]
        self.microsoft = MicrosoftPage(self._microsoft)
        tabs: list[tuple[str, QWidget]] = [
            ("Google", self.accounts),
            ("Microsoft", self.microsoft),
        ]
        self.apple = None
        if apple_mail.available():
            self.apple = ApplePage(self._apple, self.tools)
            self.apple.folders_requested.connect(
                lambda: self.navigate_requested.emit("tools_skills:folders")
            )
            tabs.append(("Apple", self.apple))
        self.account_tabs = SettingsTabs(tabs)
        self.account_tabs.current_changed.connect(self._refresh_account)
        self.communications = CommunicationsPage(settings, self.tools.toggles)
        self._stack.addWidget(self.communications.detail)
        self.communications.detail_requested.connect(self._show_whatsapp)
        self.contacts_editor = self.communications.contacts
        self._stack.addWidget(self.contacts_editor)
        self.communications.manage_contacts.clicked.connect(self._show_contacts)
        self.contacts_editor.back.clicked.connect(self._back_from_contacts)
        self.acp = ACPPage(settings)
        self.events = EventSourcesPage(settings)
        self.tabs = SettingsTabs(
            [
                ("Accounts", self.account_tabs),
                ("Communications", self.communications),
                ("ACP agents", self.acp),
                ("Event sources", self.events),
            ]
        )
        layout.addWidget(self.tabs)
        self.tabs.current_changed.connect(self._refresh_tab)
        layout.addStretch()

    def _show_whatsapp(self, opened: bool) -> None:
        self._stack.setCurrentIndex(int(opened))
        if opened:
            self.communications.refresh_accounts()
            self.communications.back.setFocus()
        else:
            self.communications.configure.setFocus()
        self._scroll_to_top()

    def _show_contacts(self) -> None:
        if self.contacts_editor.isHidden():
            self.contacts_editor.load()
        self._stack.setCurrentIndex(2)
        self.contacts_editor.back.setFocus()
        self._scroll_to_top()

    def _back_from_contacts(self) -> None:
        self._stack.setCurrentIndex(0)
        focus_in_view(self.communications.manage_contacts)

    def _scroll_to_top(self) -> None:
        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        if parent is not None:
            parent.verticalScrollBar().setValue(0)

    def _refresh_account(self) -> None:
        if not self.account_tabs.isHidden():
            page = (self.accounts, self.microsoft, self.apple)[
                self.account_tabs.bar.currentIndex()
            ]
            if page is not None:
                page.refresh()

    def _refresh_tab(self) -> None:
        self._refresh_account()
        self._stack.setCurrentIndex(0)

    def refresh(self) -> None:
        self._refresh_account()
        if not self.communications.detail.isHidden():
            self.communications.refresh_accounts()

    def reveal_search_target(self, control: str = "") -> None:
        if control.startswith("contacts_editor."):
            self._show_contacts()
        elif not self.communications.isHidden():
            self.communications.reveal_search_target(control)

    def account_settings(self) -> dict:
        return {account_config.SETTING: json.dumps(self._microsoft + self._apple)}

    def get_settings(self) -> dict:
        return {
            **self.account_settings(),
            **(self.catalog.get_settings() if self._own_catalog else {}),
            **self.communications.get_settings(),
            **self.events.get_settings(),
            **self.acp.get_settings(),
        }
