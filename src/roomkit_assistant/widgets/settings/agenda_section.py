"""Connect calendar and reminder sources independently."""

from PySide6.QtWidgets import QComboBox

from roomkit_assistant.agenda_tools import SETTINGS, providers
from roomkit_assistant.widgets.settings.controls import SettingsSection, SettingsToggle


class AgendaSettings:
    def __init__(
        self, section: SettingsSection, settings: dict, toggles: dict[str, SettingsToggle]
    ) -> None:
        self.available: set[str] = set()

        def add(name: str, label: str, hint: str) -> QComboBox:
            box = QComboBox()
            box.addItem("Not connected", "")
            for key, provider in providers(name).items():
                self.available.add(key)
                box.addItem(provider.label, key)
            selected = settings.get(SETTINGS[name], "")
            if selected and box.findData(selected) < 0:
                box.addItem("Unavailable on this device", selected)
            box.setCurrentIndex(max(0, box.findData(selected)))
            if box.count() == 1:
                hint = "No compatible source installed on this device."
                box.setEnabled(False)
            else:
                box.setEnabled(toggles[name].isChecked())
                toggles[name].toggled.connect(box.setEnabled)
            section.add_row(label, hint, box)
            return box

        self.calendar = add("get_agenda", "Calendar provider", "Read one local day at a time.")
        self.reminders = add(
            "get_reminders",
            "Reminders provider",
            "Local automations show the next occurrence of each active reminder.",
        )

    def get_settings(self) -> dict:
        return {
            SETTINGS["get_agenda"]: self.calendar.currentData(),
            SETTINGS["get_reminders"]: self.reminders.currentData(),
        }
