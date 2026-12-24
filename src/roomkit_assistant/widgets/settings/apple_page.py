"""Apple services use the accounts and local folders configured on this Mac."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from functools import partial
from typing import Any

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QComboBox, QPushButton, QVBoxLayout, QWidget
from shiboken6 import isValid

from roomkit_assistant import account_config, agenda_tools, apple_mail
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    SettingsToggle,
    label,
    show_in_view,
)
from roomkit_assistant.widgets.settings.tools_page import ToolsPage


class ApplePage(QWidget):
    folders_requested = Signal()

    def __init__(self, connections: list[dict], tools: ToolsPage) -> None:
        super().__init__()
        self._services = connections
        self._tools = tools
        self._task: asyncio.Task | None = None
        self._checks: list[tuple[QPushButton, SettingsToggle]] = []
        self.status = FeedbackLabel()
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
        self.test = self._access(
            services,
            "Mail",
            "Checks the Inbox without reading message bodies. Allow Mail under "
            "Privacy & Security → Automation in System Settings.",
            self.mail,
            apple_mail.test_access,
        )
        layout.addWidget(self.status)
        self.calendar = self._source(
            services,
            "Apple Calendar",
            "Read events for a day.",
            "get_agenda",
            tools.agenda.calendar,
            "apple-calendar",
        )
        self.test_calendar = self._access(
            services,
            "Calendar",
            "Reads today's events once and discards them. macOS asks for access the first "
            "time. To change it, open Privacy & Security → Calendars in System Settings.",
            self.calendar,
            partial(agenda_tools.check_access, "get_agenda", "apple-calendar"),
        )
        self.reminders = self._source(
            services,
            "Apple Reminders",
            "Read incomplete reminders. Enabling this replaces the current reminders provider.",
            "get_reminders",
            tools.agenda.reminders,
            "apple-reminders",
        )
        self.test_reminders = self._access(
            services,
            "Reminders",
            "Reads today's reminders once and discards them. macOS asks for access the first "
            "time. To change it, open Privacy & Security → Reminders in System Settings.",
            self.reminders,
            partial(agenda_tools.check_access, "get_reminders", "apple-reminders"),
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

    def _access(
        self,
        section: SettingsSection,
        service: str,
        hint: str,
        toggle: SettingsToggle,
        check: Callable[[], Coroutine[Any, Any, None]],
    ) -> QPushButton:
        """A row that checks what macOS lets the app read from an enabled service."""
        button = QPushButton(f"Test {service}")
        button.setAutoDefault(False)
        button.clicked.connect(lambda: self._test(service, toggle, check))
        section.add_row(f"{service} access", hint, button)
        self._checks.append((button, toggle))
        return button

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
            self.refresh()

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
        for button, toggle in self._checks:
            button.setEnabled(toggle.isChecked() and self._task is None)

    def _add_folder(self) -> None:
        before = len(self._tools.folders)
        self._tools.add_folder.click()
        if len(self._tools.folders) > before:
            self.folder_status.set_status("Folder added to Tools.", "success")

    def cancel_pending(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None

    def _test(
        self,
        service: str,
        toggle: SettingsToggle,
        check: Callable[[], Coroutine[Any, Any, None]],
    ) -> None:
        if self._task or not toggle.isChecked():
            return
        self.status.set_status(f"Checking {service} access…", "active")
        self._task = asyncio.create_task(check())
        self._task.add_done_callback(partial(self._finished, service))
        self.refresh()
        show_in_view(self.status)

    def _finished(self, service: str, task: asyncio.Task) -> None:
        if not isValid(self) or task is not self._task:
            return
        self._task = None
        self.refresh()
        try:
            task.result()
        except asyncio.CancelledError:
            self.status.set_status("")
        except (apple_mail.MailError, agenda_tools.AccessError) as exc:
            self.status.set_status(str(exc), "error")
        except Exception:
            self.status.set_status(f"Unable to verify {service} access.", "error")
        else:
            self.status.set_status(f"{service} access verified.", "success")
