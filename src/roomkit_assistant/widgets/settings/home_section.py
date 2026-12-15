"""Select one home connection and independently authorize its controls."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox

from roomkit_assistant.home_control import CONTROL, GRANT, grant
from roomkit_assistant.home_sources import PROVIDER, SERVER, connections
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    SettingsToggle,
)


class HomeSettings:
    def __init__(
        self, section: SettingsSection, settings: dict, toggles: dict[str, SettingsToggle]
    ) -> None:
        self.status = toggles["get_home_status"]
        self.control = toggles[CONTROL]
        self.server = QComboBox()
        self.server.setAccessibleName("Connection")
        self.server.setMinimumWidth(160)
        section.add_row(
            "Connection",
            "Choose a saved Hubitat server. Matching names and readings go to the model. "
            "General MCP access can stay off.",
            self.server,
        )
        self.warning = FeedbackLabel()
        self.warning.setContentsMargins(20, 10, 20, 12)
        section.add_widget(self.warning)
        self._incomplete = settings.get(PROVIDER) == "hubitat"
        self._grants: dict[str, str] = {}
        selected = settings.get(SERVER, "") if self._incomplete else ""
        enabled = self.control.isChecked()
        self.refresh(settings, selected)
        self.control.setChecked(
            bool(enabled and self._grant() and settings.get(GRANT) == self._grant())
        )
        self.status.toggled.connect(self._update)
        self.server.currentIndexChanged.connect(self._selected)

    def _grant(self) -> str:
        return self._grants.get(self.server.currentData(), "")

    def refresh(self, settings: dict, selected: str | None = None) -> None:
        """Never transfer command permission to a replacement connection."""
        previous = self._grant()
        if selected is None:
            selected = self.server.currentData()
        sources = connections(settings)
        self._grants = {key: grant(config) for key, config in sources.items()}
        with QSignalBlocker(self.server):
            self.server.clear()
            self.server.addItem("Not connected", "")
            for key, config in sources.items():
                self.server.addItem(config["name"], key)
            self.server.setCurrentIndex(max(0, self.server.findData(selected)))
        if previous != self._grant():
            self.control.setChecked(False)
        self._incomplete = bool(self._incomplete or selected) and not self.server.currentData()
        self._update()

    def _selected(self) -> None:
        self.control.setChecked(False)
        self._incomplete = False
        self._update()

    def _update(self) -> None:
        available = self.server.count() > 1
        self.server.setEnabled(available)
        self.control.setEnabled(bool(self._grant()))
        message = ""
        if not available:
            message = "Add an HTTP server named Hubitat in MCP servers to connect."
        elif self.status.isChecked() and self._incomplete:
            message = "Choose a Hubitat server to finish connecting."
        self.warning.set_status(message, "error" if self._incomplete else "neutral")

    def get_settings(self) -> dict:
        selected = self.server.currentData()
        return {
            PROVIDER: "hubitat" if selected else "",
            SERVER: selected,
            GRANT: self._grant() if self.control.isChecked() else "",
        }
