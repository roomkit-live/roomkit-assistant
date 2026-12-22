"""Tools & Skills → Built-in tools: the app's own tools, each with its switch,
the folders the file tools reach and the web search's service.

The list is ``tool_catalog.CATALOG``; MCP servers and CLI tools keep their own
switches on their tabs.  A tool this computer cannot serve (a desktop without a
window list, image generation without a provider) is never offered, whatever
its switch says.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import file_tools, network_tools, tool_catalog, web_tools
from roomkit_assistant.home_control import CONTROL
from roomkit_assistant.widgets.settings.agenda_section import AgendaSettings
from roomkit_assistant.widgets.settings.controls import (
    AdvancedSection,
    SettingRow,
    SettingsSection,
    SettingsToggle,
    label,
    navigation_link,
)
from roomkit_assistant.widgets.settings.desktop_context_section import DesktopContextSection
from roomkit_assistant.widgets.settings.home_section import HomeSettings
from roomkit_assistant.widgets.settings.maps_section import MapsSettings
from roomkit_assistant.widgets.settings.stock_section import StockSettings
from roomkit_assistant.widgets.settings.weather_section import WeatherSettings

_GROUP_HINTS = {
    "Calendar and reminders": (
        "Choose a provider below for each tool you turn on. A tool stays unavailable "
        "while its provider is set to Not connected. Your conversation model receives "
        "titles, dates, times and event locations. Apple asks for access on the first request."
    ),
    "Maps": (
        "The selected services receive the requested places. "
        "No device location or live traffic is used."
    ),
    "Weather": "The selected service receives the requested city. No device location is read.",
    "Information": "",
    "Conversation": "Lists, assistant cards, hanging up, attitudes and voice names.",
    "Memory": "Offered while conversation memory is on (Privacy).",
    "Images": "Offered once the Images tab names a provider that can run.",
    "Desktop": "What the assistant does beside you on this computer.",
    "Files": "Only in the folders below; nothing elsewhere is read.",
    "Local network": (
        "Use on trusted networks only. Your conversation model may receive device names, "
        "addresses, models and services. Unavailable in joined calls and background tasks."
    ),
    "Web": "Background tasks get these too, to look things up while you talk.",
}


class ToolsPage(QWidget):
    def __init__(self, settings: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(
            label(
                "Turn off what the assistant should not use in a conversation. A tool "
                "this computer cannot serve is never offered.",
                "settingsHint",
            )
        )
        self.sections: dict[str, AdvancedSection] = {}
        self.disclosure = navigation_link("Expand all")
        self.disclosure.clicked.connect(self._toggle_sections)
        layout.addWidget(self.disclosure, 0, Qt.AlignRight)
        off = tool_catalog.disabled_tools(settings)
        # Names this catalogue does not know (an older or newer release) stay off.
        self._unknown_off = off - {entry.name for entry in tool_catalog.CATALOG}
        self.toggles: dict[str, SettingsToggle] = {}
        self.first_toggle: SettingsToggle | None = None
        # One set of permissions across the Tools and Communications tabs.
        for entry in tool_catalog.CATALOG:
            toggle = SettingsToggle(entry.label, entry.name not in off)
            toggle.setObjectName(f"tool_{entry.name}")
            self.toggles[entry.name] = toggle
        for group in tool_catalog.GROUPS:
            if group in tool_catalog.COMMUNICATION_GROUPS:
                continue
            content = QWidget()
            body = QVBoxLayout(content)
            body.setContentsMargins(0, 0, 0, 8)
            section = SettingsSection("", _GROUP_HINTS.get(group, ""))
            if group == "Local network":
                self.network_access = SettingsToggle(
                    "Allow network tools", settings.get(network_tools.SETTING) is True
                )
                self.network_access.setObjectName(network_tools.SETTING)
                section.add_row(
                    "Allow network tools",
                    "Check the network on request. Device automations are managed separately.",
                    self.network_access,
                )
            for entry in (e for e in tool_catalog.CATALOG if e.group == group):
                toggle = self.toggles[entry.name]
                if group == "Local network":
                    toggle.setEnabled(self.network_access.isChecked())
                    self.network_access.toggled.connect(toggle.setEnabled)
                self.first_toggle = self.first_toggle or toggle
                description = f"{entry.description} · {entry.name}"
                if entry.name == "manage_automations":
                    from roomkit_assistant.skill_tasks.service import available

                    if not available():
                        toggle.setEnabled(False)
                        description = (
                            "Install roomkit-tools with scheduled skill support and restart."
                        )
                section.add_row(entry.label, description, toggle)
                if entry.name == "manage_watches":
                    self.stocks = StockSettings(section, settings, toggle)
            body.addWidget(section)
            if group == "Desktop":
                self.desktop_context = DesktopContextSection(settings)
                body.addWidget(self.desktop_context)
            elif group == "Files":
                body.addWidget(self._folders_section(settings))
            elif group == "Calendar and reminders":
                self.agenda = AgendaSettings(section, settings, self.toggles)
            elif group == "Smart home":
                self.home = HomeSettings(section, settings, self.toggles)
            elif group == "Maps":
                self.maps = MapsSettings(section, settings, self.toggles["get_route"])
            elif group == "Weather":
                self.weather = WeatherSettings(section, settings, self.toggles["get_weather"])
            elif group == "Web":
                self._add_search_rows(section, settings)
            fold = AdvancedSection(group, content)
            self.sections[group] = fold
            layout.addWidget(fold)
            fold.button.toggled.connect(self._update_disclosure)
            for entry in tool_catalog.CATALOG:
                if entry.group == group:
                    self.toggles[entry.name].toggled.connect(partial(self._count, group))
            self._count(group)

    def _count(self, group: str, _checked: bool = False) -> None:
        switches = [self.toggles[e.name] for e in tool_catalog.CATALOG if e.group == group]
        checked = sum(switch.isChecked() for switch in switches)
        self.sections[group].set_title(f"{group}  ·  {checked}/{len(switches)} selected")

    def reveal(self, widget: QWidget) -> None:
        for section in self.sections.values():
            if section.isAncestorOf(widget):
                section.set_expanded(True)
                break

    def _update_disclosure(self) -> None:
        opened = any(section.button.isChecked() for section in self.sections.values())
        self.disclosure.setText("Collapse all" if opened else "Expand all")

    def _toggle_sections(self) -> None:
        expand = not any(section.button.isChecked() for section in self.sections.values())
        for section in self.sections.values():
            section.set_expanded(expand)

    # -- Folders -------------------------------------------------------------

    def _folders_section(self, settings: dict) -> SettingsSection:
        self._folders_were_default = not settings.get(file_tools.SETTING)
        self.folders = file_tools.chosen_folders(settings)
        self.folder_section = SettingsSection(
            "Folders",
            "The file tools reach these folders and what they hold, nothing else.",
        )
        self._folder_rows = QWidget()
        self._folder_rows_layout = QVBoxLayout(self._folder_rows)
        self._folder_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._folder_rows_layout.setSpacing(0)
        self.folder_section.add_widget(self._folder_rows)
        self.add_folder = QPushButton("Add…")
        self.add_folder.setCursor(Qt.PointingHandCursor)
        self.add_folder.clicked.connect(self._browse)
        self.folder_section.add_row(
            "Add a folder", "Downloads, Desktop and Documents by default.", self.add_folder
        )
        self._show_folders()
        return self.folder_section

    def _show_folders(self) -> None:
        while self._folder_rows_layout.count():
            item = self._folder_rows_layout.takeAt(0)
            row = item.widget() if item is not None else None
            if row is not None:
                row.deleteLater()
        if not self.folders:
            self._folder_rows_layout.addWidget(
                SettingRow("No folder", "The file tools are not offered.", QWidget())
            )
        for index, folder in enumerate(self.folders):
            if index:
                separator = QFrame()
                separator.setObjectName("settingsSeparator")
                separator.setFixedHeight(1)
                self._folder_rows_layout.addWidget(separator)
            remove = QPushButton("Remove")
            remove.setCursor(Qt.PointingHandCursor)
            remove.clicked.connect(lambda _checked=False, f=folder: self._remove(f))
            self._folder_rows_layout.addWidget(SettingRow(str(folder), "", remove))

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Folder the assistant may use", "")
        if folder and Path(folder) not in self.folders:
            self.folders.append(Path(folder))
            self._folders_were_default = False
            self._show_folders()

    def _remove(self, folder: Path) -> None:
        self.folders = [f for f in self.folders if f != folder]
        self._folders_were_default = False
        self._show_folders()

    # -- Web search ----------------------------------------------------------

    def _add_search_rows(self, section: SettingsSection, settings: dict) -> None:
        self.search_provider = QComboBox()
        for value, title in web_tools.SEARCH_PROVIDERS:
            self.search_provider.addItem(title, value)
        saved = settings.get(web_tools.PROVIDER_SETTING) or "exa"
        self.search_provider.setCurrentIndex(max(self.search_provider.findData(saved), 0))
        section.add_row(
            "Search with",
            "Exa needs no account: your searches go to Exa. OpenAI uses the key of "
            "Providers and bills it.",
            self.search_provider,
        )
        self.search_model = QLineEdit(str(settings.get(web_tools.MODEL_SETTING) or ""))
        self.search_model.setPlaceholderText(str(settings.get("vc_openai_model") or ""))
        section.add_row(
            "OpenAI model",
            "One that supports OpenAI's web search; empty for the conversation's OpenAI model.",
            self.search_model,
        )
        self.search_provider.currentIndexChanged.connect(self._update_search)
        self._update_search()

    def _update_search(self) -> None:
        self.search_model.setEnabled(self.search_provider.currentData() == "openai")

    # -- Settings ------------------------------------------------------------

    def get_settings(self) -> dict:
        # Home control uses an endpoint-specific opt-in, never the default-on catalogue.
        off = {
            name
            for name, toggle in self.toggles.items()
            if name != CONTROL and not toggle.isChecked()
        }
        return {
            tool_catalog.SETTING: tool_catalog.stored(off | self._unknown_off),
            # Untouched defaults stay empty: they follow the desktop's folders.
            file_tools.SETTING: (
                "" if self._folders_were_default else file_tools.stored(self.folders)
            ),
            **self.desktop_context.get_settings(),
            **self.agenda.get_settings(),
            **self.home.get_settings(),
            **self.maps.get_settings(),
            **self.weather.get_settings(),
            **self.stocks.get_settings(),
            network_tools.SETTING: self.network_access.isChecked(),
            web_tools.PROVIDER_SETTING: self.search_provider.currentData() or "exa",
            web_tools.MODEL_SETTING: self.search_model.text().strip(),
        }
