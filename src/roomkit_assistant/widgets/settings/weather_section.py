"""Weather backend and location are chosen by the user, never by tool arguments."""

from importlib.util import find_spec

from PySide6.QtWidgets import QComboBox, QLineEdit

from roomkit_assistant.weather_tools import PROVIDERS
from roomkit_assistant.widgets.settings.controls import SettingsSection, SettingsToggle


class WeatherSettings:
    def __init__(self, section: SettingsSection, settings: dict, toggle: SettingsToggle) -> None:
        self.provider = QComboBox()
        for name, title in PROVIDERS:
            self.provider.addItem(title, name)
        self.provider.setCurrentIndex(
            max(0, self.provider.findData(settings.get("weather_provider", "open-meteo")))
        )
        hint = (
            "Open-Meteo works without an API key."
            if find_spec("roomkit_tools.weather") is not None
            else "Direct forecasts require a build of roomkit-tools with weather support."
        )
        section.add_row("Weather provider", hint, self.provider)
        self.city = QLineEdit(str(settings.get("weather_location") or ""))
        self.city.setPlaceholderText("City, country")
        self.city.setMaxLength(96)
        section.add_row(
            "Default city", "Optional. Used when you ask about local weather.", self.city
        )
        self.key = QLineEdit(str(settings.get("openweathermap_api_key") or ""))
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        section.add_row(
            "OpenWeatherMap key", "Only sent to OpenWeatherMap when selected.", self.key
        )

        def update() -> None:
            enabled = toggle.isChecked()
            self.provider.setEnabled(enabled)
            self.city.setEnabled(enabled)
            self.key.setEnabled(enabled and self.provider.currentData() == "openweathermap")

        self.provider.currentIndexChanged.connect(update)
        toggle.toggled.connect(update)
        update()

    def get_settings(self) -> dict:
        return {
            "weather_provider": self.provider.currentData(),
            "weather_location": self.city.text().strip(),
            "openweathermap_api_key": self.key.text().strip(),
        }
