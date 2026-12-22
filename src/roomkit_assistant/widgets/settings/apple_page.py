"""Apple services use the accounts and local folders configured on this Mac."""

from __future__ import annotations

import asyncio

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QComboBox, QPushButton, QVBoxLayout, QWidget
from shiboken6 import isValid

from roomkit_assistant import account_config, apple_mail
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    SettingsToggle,
    label,
)
from roomkit_assistant.widgets.settings.tools_page import ToolsPage


class ApplePage(QWidget):
    folders_requested = Signal()

    def __init__(self, connections: list[dict], tools: ToolsPage) -> None:
        super().__init__()
        self._services = connections
        self._tools = tools
        self._task: asyncio.Task | None = None
        self.destroyed.connect(lambda: self.cancel_pending())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(22)
        services = SettingsSection(
            "Apple apps on this Mac",
            "Use the accounts already set up in macOS, including iCloud. "
            "Your Mac may ask for permission the first time you use each app.",
        )
        layout.addWidget(services)
        self.mail = SettingsToggle("Apple Mail", any(map(account_config.configured, connections)))
        services.add_row(
            "Apple Mail",
            "Read only. List up to 20 messages and read individual emails from the "
            "combined Inbox of all accounts in Mail.",
            self.mail,
        )
        self.mail.toggled.connect(self._change_mail)
        self.test = QPushButton("Test Mail")
        self.test.setAutoDefault(False)
        self.test.clicked.connect(self._test_mail)
        services.add_row(
            "Mail access",
            "Checks the Inbox without reading message bodies. Allow Mail under "
            "Privacy & Security → Automation in System Settings.",
            self.test,
        )
        self.status = FeedbackLabel()
        layout.addWidget(self.status)
        self.calendar = self._source(
            services,
            "Apple Calendar",
            "Read events for a day.",
            "get_agenda",
            tools.agenda.calendar,
            "apple-calendar",
        )
        self.reminders = self._source(
            services,
            "Apple Reminders",
            "Read incomplete reminders. Enabling this replaces the current reminders provider.",
            "get_reminders",
            tools.agenda.reminders,
            "apple-reminders",
        )
        drive = SettingsSection(
            "iCloud Drive",
            "Choose a folder under iCloud Drive in Finder. The same file tools and permissions "
            "apply to all selected folders, including tools that move or trash files.",
        )
        layout.addWidget(drive)
        self.add_folder = QPushButton("Add folder…")
        self.add_folder.setAutoDefault(False)
        self.add_folder.clicked.connect(self._add_folder)
        drive.add_row(
            "Choose a folder", "Use Download Now in Finder for cloud-only files.", self.add_folder
        )
        self.manage = QPushButton("Manage folders")
        self.manage.setAutoDefault(False)
        self.manage.clicked.connect(self.folders_requested)
        drive.add_row(
            "File access",
            "Review or remove folders in Tools & Skills → Built-in tools.",
            self.manage,
        )
        self.folder_status = FeedbackLabel()
        layout.addWidget(self.folder_status)
        layout.addWidget(
            label(
                "Calendar and reminder choices are shared with Tools. During conversations, "
                "your AI provider may receive email, event, reminder and file contents.",
                "settingsHint",
            )
        )
        self.refresh()

    def _source(
        self,
        section: SettingsSection,
        title: str,
        hint: str,
        name: str,
        box: QComboBox,
        key: str,
    ) -> SettingsToggle:
        toggle = SettingsToggle(title)
        switch = self._tools.toggles[name]
        index = box.findData(key)
        available = key in self._tools.agenda.available
        toggle.setEnabled(available)
        section.add_row(title, hint if available else "Unavailable on this Mac.", toggle)

        def change(checked: bool) -> None:
            if checked:
                switch.setChecked(True)
                box.setCurrentIndex(index)
            elif box.currentData() == key:
                box.setCurrentIndex(0)

        def sync() -> None:
            with QSignalBlocker(toggle):
                toggle.setChecked(switch.isChecked() and box.currentData() == key)

        toggle.toggled.connect(change)
        box.currentIndexChanged.connect(sync)
        switch.toggled.connect(sync)
        sync()
        return toggle

    def _change_mail(self, checked: bool) -> None:
        self.cancel_pending()
        self._services[:] = [account_config.apple_service()] if checked else []
        self.status.set_status("")
        self.refresh()

    def refresh(self) -> None:
        self.test.setEnabled(self.mail.isChecked() and self._task is None)

    def _add_folder(self) -> None:
        before = len(self._tools.folders)
        self._tools.add_folder.click()
        if len(self._tools.folders) > before:
            self.folder_status.set_status("Folder added to Tools.", "success")

    def cancel_pending(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None

    def _test_mail(self) -> None:
        if self._task or not self.mail.isChecked():
            return
        self.status.set_status("Checking Mail access…", "active")
        self._task = asyncio.create_task(apple_mail.test_access())
        self._task.add_done_callback(self._finished)
        self.refresh()

    def _finished(self, task: asyncio.Task) -> None:
        if not isValid(self) or task is not self._task:
            return
        self._task = None
        self.refresh()
        try:
            task.result()
        except asyncio.CancelledError:
            self.status.set_status("")
        except apple_mail.MailError as exc:
            self.status.set_status(str(exc), "error")
        except Exception:
            self.status.set_status("Unable to verify Mail access.", "error")
        else:
            self.status.set_status("Inbox access verified.", "success")
