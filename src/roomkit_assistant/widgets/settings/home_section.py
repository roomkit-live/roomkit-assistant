"""One explicit choice binds a read-only home provider and its saved server."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox

from roomkit_assistant.home_sources import PROVIDER, SERVER, connections
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    SettingsToggle,
)


class HomeSettings:
    def __init__(self, section: SettingsSection, settings: dict, toggle: SettingsToggle) -> None:
        self._toggle = toggle
        self.server = QComboBox()
        self.server.setAccessibleName("Read-only connection")
        self.server.setMinimumWidth(160)
        section.add_row(
            "Read-only connection",
            "Choose a saved Hubitat server. Only matching device names and readings go to "
            "the model. General MCP access can stay off.",
            self.server,
        )
        self.warning = FeedbackLabel()
        self.warning.setContentsMargins(20, 10, 20, 12)
        section.add_widget(self.warning)
        self._incomplete = settings.get(PROVIDER) == "hubitat"
        selected = settings.get(SERVER, "") if self._incomplete else ""
        self.refresh(settings, selected)
        toggle.toggled.connect(self._update)
        self.server.currentIndexChanged.connect(self._selected)

    def refresh(self, settings: dict, selected: str | None = None) -> None:
        """Reflect edits made in MCP servers without choosing a connection for the user."""
        if selected is None:
            selected = self.server.currentData()
        with QSignalBlocker(self.server):
            self.server.clear()
            self.server.addItem("Not connected", "")
            for key, config in connections(settings).items():
                self.server.addItem(config["name"], key)
            self.server.setCurrentIndex(max(0, self.server.findData(selected)))
        self._incomplete = bool(self._incomplete or selected) and not self.server.currentData()
        self._update()

    def _selected(self) -> None:
        self._incomplete = False
        self._update()

    def _update(self) -> None:
        enabled = self._toggle.isChecked()
        available = self.server.count() > 1
        self.server.setEnabled(enabled and available)
        message = ""
        if enabled and not available:
            message = "Add an HTTP server named Hubitat in MCP servers to read device states."
        elif enabled and self._incomplete:
            message = "Choose a Hubitat server to finish connecting."
        self.warning.set_status(message, "error" if self._incomplete else "neutral")

    def get_settings(self) -> dict:
        selected = self.server.currentData()
        return {PROVIDER: "hubitat" if selected else "", SERVER: selected}
