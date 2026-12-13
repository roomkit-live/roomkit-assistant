"""Choose when to listen and where to deliver each observation."""

from __future__ import annotations

import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QFileDialog, QLabel, QPushButton, QVBoxLayout, QWidget

from roomkit_assistant import desktop_events as desktop
from roomkit_assistant import network_events as network
from roomkit_assistant.conversations import ConversationStore
from roomkit_assistant.event_sources import PDF_SETTING
from roomkit_assistant.widgets.settings.controls import (
    SettingRow,
    SettingsSection,
    SettingsToggle,
    label,
)
from roomkit_assistant.widgets.settings.event_delivery import Delivery
from roomkit_assistant.widgets.settings.schedules import Schedules


class EventSourcesPage(QWidget):
    def __init__(self, settings: dict) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(24)
        layout.addWidget(
            label(
                "Notifications, notes and tasks work while the app runs, even in the tray. "
                "Files already in a folder when watching starts are skipped.",
                "settingsHint",
            )
        )
        try:
            rooms = [(c.id, c.title) for c in ConversationStore().list() if c.persistent]
        except sqlite3.Error:
            rooms = []
            layout.addWidget(label("Saved conversations are unavailable.", "settingsHint"))

        downloads = SettingsSection("Finished downloads")
        self.downloads_events = SettingsToggle(
            "Finished downloads", bool(settings.get(desktop.DOWNLOADS_SETTING))
        )
        self.downloads_events.setObjectName(desktop.DOWNLOADS_SETTING)
        downloads.add_row(
            "Watch downloads", "Wait for each file to finish.", self.downloads_events
        )
        self._downloads_folder = str(settings.get(desktop.DOWNLOADS_FOLDER_SETTING) or "")
        self.change_downloads = QPushButton("Change…")
        self.change_downloads.clicked.connect(self._choose_downloads)
        self._download_path = self._folder_row(
            downloads, "Downloads folder", self.change_downloads
        )
        self.pdf_only = SettingsToggle("PDFs only", bool(settings.get(PDF_SETTING)))
        self.pdf_only.setObjectName(PDF_SETTING)
        downloads.add_row("PDFs only", "Match file names ending in .pdf.", self.pdf_only)
        self.downloads = Delivery(settings, desktop.DOWNLOADS_SETTING, rooms)
        downloads.add_widget(self.downloads)
        self.downloads_events.toggled.connect(self._update)
        layout.addWidget(downloads)

        folder = SettingsSection(
            "Event folder",
            "Live can share the contents of small text files. Names starting with fyi- stay "
            "silent in Live. Background notices use file names only.",
        )
        self._events_folder = str(settings.get(desktop.FOLDER_SETTING) or "")
        self.events_folder_button = QPushButton()
        self.events_folder_button.clicked.connect(self._choose_events_folder)
        self._events_path = self._folder_row(folder, "Watch a folder", self.events_folder_button)
        self.folder = Delivery(settings, desktop.FOLDER_SETTING, rooms)
        folder.add_widget(self.folder)
        layout.addWidget(folder)
        devices = SettingsSection(
            "Local network",
            "Checks the local network when enabled, then listens for new devices. "
            "Devices already present are skipped. "
            "Saved notes can show the device name. Notifications keep it private.",
        )
        self.devices = SettingsToggle("New devices", bool(settings.get(network.SETTING)))
        self.devices.setObjectName(network.SETTING)
        self.devices.setEnabled(network.available())
        devices.add_row(
            "New devices",
            "Only enable on trusted networks. Your system may ask for access."
            if network.available()
            else "Requires a version of roomkit-tools with network events.",
            self.devices,
        )
        returns_key = network.SETTING + "_include_returns"
        self.include_returns = SettingsToggle(
            "Include returning devices", bool(settings.get(returns_key))
        )
        self.include_returns.setObjectName(returns_key)
        self.include_returns.setEnabled(self.devices.isChecked() and network.available())
        self.devices.toggled.connect(self.include_returns.setEnabled)
        devices.add_row(
            "Include returning devices",
            "Only after a detected departure. A quick restart may go unnoticed.",
            self.include_returns,
        )
        self.departure_delay = QComboBox()
        self.departure_delay.setObjectName(network.GRACE_SETTING)
        for period, title in network.GRACE_OPTIONS.items():
            self.departure_delay.addItem(title, period)
        period = network.grace_period_ms(settings.get(network.GRACE_SETTING))
        self.departure_delay.setCurrentIndex(self.departure_delay.findData(period))
        self.departure_delay.setEnabled(self.devices.isChecked() and network.available())
        self.devices.toggled.connect(self.departure_delay.setEnabled)
        devices.add_row(
            "Check for departures after",
            "After this much silence, RoomKit checks three times before marking a device "
            "as gone. Shorter delays increase network traffic.",
            self.departure_delay,
        )
        self.network = Delivery(settings, network.SETTING, rooms, source="device")
        self.network.setEnabled(self.devices.isChecked())
        self.devices.toggled.connect(self.network.setEnabled)
        devices.add_widget(self.network)
        self.network.setVisible(network.available())
        layout.addWidget(devices)
        self.schedules = Schedules(settings, rooms)
        layout.addWidget(self.schedules)
        self._update()

    @staticmethod
    def _folder_row(section: SettingsSection, title: str, button: QPushButton) -> QLabel:
        button.setCursor(Qt.PointingHandCursor)
        row = SettingRow(title, "", button)
        section.add_widget(row)
        path = label("", "settingsHint")
        path.setTextFormat(Qt.PlainText)
        path.setContentsMargins(20, 0, 20, 16)
        section.content.addWidget(path)
        return path

    def set_memory(self, enabled: bool) -> None:
        self.downloads.set_memory(enabled)
        self.folder.set_memory(enabled)
        self.schedules.set_memory(enabled)
        self.network.set_memory(enabled)

    def set_task_model(self, model: str) -> None:
        self.schedules.task_model = model
        for delivery in self.findChildren(Delivery):
            delivery.set_task_model(model)

    def _update(self) -> None:
        enabled = self.downloads_events.isChecked()
        self.downloads.setEnabled(enabled)
        self.pdf_only.setEnabled(enabled)
        path = self._downloads_folder or desktop.default_downloads()
        self._download_path.setText(str(path) if path else "Choose a downloads folder.")
        self.change_downloads.setAccessibleDescription(self._download_path.text())
        self._events_path.setText(self._events_folder or "No folder selected.")
        self.events_folder_button.setAccessibleDescription(self._events_path.text())
        self.events_folder_button.setText("Remove" if self._events_folder else "Choose…")
        self.folder.setEnabled(bool(self._events_folder))

    def _choose_downloads(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Folder downloads finish in", "")
        if folder:
            self._downloads_folder = folder
            self._update()

    def _choose_events_folder(self) -> None:
        self._events_folder = (
            ""
            if self._events_folder
            else QFileDialog.getExistingDirectory(self, "Folder of desktop events", "")
        )
        self._update()

    def get_settings(self) -> dict:
        return {
            desktop.DOWNLOADS_SETTING: self.downloads_events.isChecked(),
            desktop.DOWNLOADS_FOLDER_SETTING: self._downloads_folder,
            desktop.FOLDER_SETTING: self._events_folder,
            PDF_SETTING: self.pdf_only.isChecked(),
            **self.downloads.get_settings(),
            **self.folder.get_settings(),
            network.SETTING: self.devices.isChecked(),
            network.SETTING + "_include_returns": self.include_returns.isChecked(),
            network.GRACE_SETTING: self.departure_delay.currentData(),
            **self.network.get_settings(),
            **self.schedules.get_settings(),
        }
