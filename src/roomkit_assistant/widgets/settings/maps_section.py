"""Routing settings belong to the host and stay out of the model's arguments."""

from importlib.util import find_spec

from PySide6.QtWidgets import QComboBox, QLineEdit

from roomkit_assistant.route_tools import PROVIDERS
from roomkit_assistant.widgets.settings.controls import SettingsSection, SettingsToggle


class MapsSettings:
    def __init__(self, section: SettingsSection, settings: dict, toggle: SettingsToggle) -> None:
        self.provider = QComboBox()
        for name, title in PROVIDERS:
            self.provider.addItem(title, name)
        self.provider.setCurrentIndex(
            max(0, self.provider.findData(settings.get("route_provider", "osrm")))
        )
        hint = (
            "For occasional use without a key, Photon resolves places and OSRM calculates routes."
            if find_spec("roomkit_tools.maps") is not None
            else "Direct routes require a build of roomkit-tools with maps support."
        )
        section.add_row("Route provider", hint, self.provider)
        self.key = QLineEdit(str(settings.get("graphhopper_api_key") or ""))
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        section.add_row("GraphHopper key", "Only sent to GraphHopper when selected.", self.key)

        def update() -> None:
            enabled = toggle.isChecked()
            self.provider.setEnabled(enabled)
            self.key.setEnabled(enabled and self.provider.currentData() == "graphhopper")

        self.provider.currentIndexChanged.connect(update)
        toggle.toggled.connect(update)
        update()

    def get_settings(self) -> dict:
        return {
            "route_provider": self.provider.currentData(),
            "graphhopper_api_key": self.key.text().strip(),
        }
