"""Skills, external servers and local tools share one Settings destination."""

import json

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget

from roomkit_assistant import account_config, apple_mail
from roomkit_assistant.widgets.settings.accounts_page import AccountsPage, MicrosoftPage
from roomkit_assistant.widgets.settings.acp_page import ACPPage
from roomkit_assistant.widgets.settings.apple_page import ApplePage
from roomkit_assistant.widgets.settings.cli_tools_page import _CliToolsPage
from roomkit_assistant.widgets.settings.communications_page import CommunicationsPage
from roomkit_assistant.widgets.settings.controls import SettingsTabs, page_layout
from roomkit_assistant.widgets.settings.event_sources_page import EventSourcesPage
from roomkit_assistant.widgets.settings.integration_controls import DetailStack
from roomkit_assistant.widgets.settings.mcp_page import _MCPPage
from roomkit_assistant.widgets.settings.skills import _SkillsPage
from roomkit_assistant.widgets.settings.tool_search_section import ToolSearchSection
from roomkit_assistant.widgets.settings.tools_page import ToolsPage


class IntegrationsPage(QWidget):
    def __init__(self, settings: dict, parent=None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self._stack = DetailStack()
        root.addWidget(self._stack)
        overview = QWidget()
        self._stack.addWidget(overview)
        layout = page_layout(
            overview, "Integrations", "Give your assistant the tools and skills it needs."
        )
        settings = account_config.migrate(settings)
        self.skills = _SkillsPage(settings)
        self.mcp = _MCPPage(settings)
        self.tools = ToolsPage(settings)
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
            self.apple.folders_requested.connect(self._show_folders)
            tabs.append(("Apple", self.apple))
        self.account_tabs = SettingsTabs(tabs)
        self.account_tabs.current_changed.connect(self._refresh_account)
        self.cli = _CliToolsPage(settings)
        self.communications = CommunicationsPage(settings, self.tools.toggles)
        self._stack.addWidget(self.communications.detail)
        self.communications.detail_requested.connect(self._show_whatsapp)
        self.acp = ACPPage(settings)
        self.events = EventSourcesPage(settings)
        self.tabs = SettingsTabs(
            [
                ("MCP servers", self.mcp),
                ("CLI tools", self.cli),
                ("Skills", self.skills),
                ("Tools", self.tools),
                ("ACP agents", self.acp),
                ("Event sources", self.events),
                ("Communications", self.communications),
                ("Accounts", self.account_tabs),
            ]
        )
        layout.addWidget(self.tabs)
        # Tool search applies to the whole catalogue and lives below the tool tabs.
        self.tool_search = ToolSearchSection(settings)
        self.tabs.current_changed.connect(self._refresh_tab)
        layout.addWidget(self.tool_search)
        layout.addStretch()

    def _show_whatsapp(self, opened: bool) -> None:
        self._stack.setCurrentIndex(int(opened))
        if opened:
            self.communications.refresh_accounts()
            self.communications.back.setFocus()
        else:
            self.communications.configure.setFocus()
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

    def _show_folders(self) -> None:
        self.tabs.bar.setCurrentIndex(3)
        self.tools.reveal(self.tools.add_folder)
        QTimer.singleShot(0, self, self._focus_folders)

    def _focus_folders(self) -> None:
        self.tools.add_folder.setFocus()
        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        if isinstance(parent, QScrollArea):
            parent.ensureWidgetVisible(self.tools.folder_section)

    def _refresh_tab(self) -> None:
        self.tool_search.setVisible(
            self.communications.isHidden() and self.account_tabs.isHidden()
        )
        self._refresh_account()
        self._stack.setCurrentIndex(0)
        if not self.tools.isHidden():
            self.tools.home.refresh(self.mcp.get_settings())

    def refresh(self) -> None:
        if not self.communications.detail.isHidden():
            self.communications.refresh_accounts()
        self.skills._refresh_skills()
        self.mcp.catalog.refresh()
        self.cli.catalog.refresh()

    def reveal_search_target(self, control: str = "") -> None:
        current = self.tabs.bar.currentIndex()
        if current == 6:
            self.communications.reveal_search_target(control)
        elif current == 2:
            view = 1 if "_marketplace_tab" in control else 2 if "sources" in control else 0
            self.skills.show_view(view)
            self.skills._my_skills_tab.search.clear()
            self.skills._my_skills_tab.availability.setCurrentIndex(0)
            self.skills.sources.search.clear()
        elif current in (0, 1):
            page = self.mcp if current == 0 else self.cli
            page._show_list()
            page.catalog.search.clear()
            if current == 0 and control.startswith("mcp.discover."):
                self.mcp.views.bar.setCurrentIndex(1)
                self.mcp.discover.search.clear()

    def account_settings(self) -> dict:
        return {account_config.SETTING: json.dumps(self._microsoft + self._apple)}

    def get_settings(self) -> dict:
        return {
            **self.account_settings(),
            **self.skills.get_settings(),
            **self.mcp.get_settings(),
            **self.cli.get_settings(),
            **self.tools.get_settings(),
            **self.communications.get_settings(),
            **self.events.get_settings(),
            **self.acp.get_settings(),
            **self.tool_search.get_settings(),
        }
