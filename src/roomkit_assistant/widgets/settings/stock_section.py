"""Opt in to stock monitoring with a personal provider key."""

from PySide6.QtWidgets import QComboBox, QLineEdit

from roomkit_assistant.follow_ups import stock
from roomkit_assistant.widgets.settings.controls import SettingsSection, SettingsToggle


class StockSettings:
    def __init__(self, section: SettingsSection, settings: dict, toggle: SettingsToggle) -> None:
        self.provider = QComboBox()
        self.provider.addItem("Not connected", "")
        self.provider.addItem(stock.LABEL, stock.PROVIDER)
        selected = settings.get("stock_provider", stock.PROVIDER)
        self.provider.setCurrentIndex(max(0, self.provider.findData(selected)))
        supported = stock.available()
        section.add_row(
            "Stock follow-ups",
            "Checks use regular-session quotes. Exchange access and delays depend on your plan."
            if supported
            else "Stock follow-ups require a newer build of roomkit-tools.",
            self.provider,
        )
        self.key = QLineEdit(str(settings.get(stock.KEY) or ""))
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("API key")
        section.add_row(
            "Twelve Data key",
            "Add your key to enable stock alerts. Each check sends the symbol and exchange.",
            self.key,
        )

        def update() -> None:
            enabled = supported and toggle.isChecked()
            self.provider.setEnabled(enabled)
            self.key.setEnabled(enabled and self.provider.currentData() == stock.PROVIDER)

        self.provider.currentIndexChanged.connect(update)
        toggle.toggled.connect(update)
        update()

    def get_settings(self) -> dict:
        return {"stock_provider": self.provider.currentData(), stock.KEY: self.key.text().strip()}
