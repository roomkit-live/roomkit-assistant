"""The shared tool catalogue, its search strategy and locally enabled skills."""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QScrollArea, QWidget

from roomkit_assistant import account_config
from roomkit_assistant.widgets.settings.cli_tools_page import _CliToolsPage
from roomkit_assistant.widgets.settings.controls import SettingsTabs, page_layout
from roomkit_assistant.widgets.settings.mcp_page import _MCPPage
from roomkit_assistant.widgets.settings.skills import _SkillsPage
from roomkit_assistant.widgets.settings.tool_search_section import ToolSearchSection
from roomkit_assistant.widgets.settings.tools_page import ToolsPage

TOOL_TABS = {"general": 0, "tools": 1, "mcp": 2, "cli": 3, "skills": 4}


class ToolsSkillsPage(QWidget):
    def __init__(self, settings: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = page_layout(
            self,
            "Tools & Skills",
            "Choose which tools and skills are available to your assistant.",
        )
        settings = account_config.migrate(settings)
        self.tool_search = ToolSearchSection(settings)
        self.tools = ToolsPage(settings)
        self.mcp = _MCPPage(settings)
        self.cli = _CliToolsPage(settings)
        self.skills = _SkillsPage(settings)
        self.tabs = SettingsTabs(
            [
                ("General", self.tool_search),
                ("Built-in tools", self.tools),
                ("MCP servers", self.mcp),
                ("CLI tools", self.cli),
                ("Skills", self.skills),
            ]
        )
        layout.addWidget(self.tabs)
        layout.addStretch()
        self.tabs.current_changed.connect(self._refresh_tab)

    def _refresh_tab(self) -> None:
        if not self.tools.isHidden():
            self.tools.home.refresh(self.mcp.get_settings())

    def refresh(self) -> None:
        self._refresh_tab()
        self.skills._refresh_skills()
        self.mcp.catalog.refresh()
        self.cli.catalog.refresh()

    def show_folders(self) -> None:
        self.tabs.bar.setCurrentIndex(TOOL_TABS["tools"])
        self.tools.reveal(self.tools.add_folder)
        QTimer.singleShot(0, self, self._focus_folders)

    def _focus_folders(self) -> None:
        self.tools.add_folder.setFocus()
        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        if isinstance(parent, QScrollArea):
            parent.ensureWidgetVisible(self.tools.folder_section)

    def reveal_search_target(self, control: str = "") -> None:
        if not self.skills.isHidden():
            view = 1 if "_marketplace_tab" in control else 2 if "sources" in control else 0
            self.skills.show_view(view)
            self.skills._my_skills_tab.search.clear()
            self.skills._my_skills_tab.availability.setCurrentIndex(0)
            self.skills.sources.search.clear()
        elif not self.mcp.isHidden() or not self.cli.isHidden():
            page = self.cli if self.mcp.isHidden() else self.mcp
            page._show_list()
            page.catalog.search.clear()
            if control.startswith("mcp.discover."):
                self.mcp.views.bar.setCurrentIndex(1)
                self.mcp.discover.search.clear()

    def get_settings(self) -> dict:
        return {
            **self.tool_search.get_settings(),
            **self.tools.get_settings(),
            **self.mcp.get_settings(),
            **self.cli.get_settings(),
            **self.skills.get_settings(),
        }
