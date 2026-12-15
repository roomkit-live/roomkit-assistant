"""Accounts shared by calls and private messages, with separate permissions."""

from __future__ import annotations

from PySide6.QtWidgets import QTextEdit, QVBoxLayout, QWidget

from roomkit_assistant import tool_catalog
from roomkit_assistant.message_backends import WHATSAPP_MESSAGES
from roomkit_assistant.message_tools import SEND
from roomkit_assistant.phone_contacts import LOOKUP
from roomkit_assistant.widgets.settings.controls import (
    SettingRow,
    SettingsSection,
    SettingsToggle,
)
from roomkit_assistant.widgets.settings.phone_section import PhoneSettings
from roomkit_assistant.widgets.settings.sip_section import SipAccount
from roomkit_assistant.widgets.settings.whatsapp import WhatsAppLink


class CommunicationsPage(QWidget):
    def __init__(self, settings: dict, toggles: dict[str, SettingsToggle]) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(24)

        accounts = SettingsSection(
            "Accounts",
            "Calls and messages are unavailable in joined calls and background tasks.",
        )
        self.whatsapp = WhatsAppLink()
        self.sip = SipAccount(settings)
        accounts.add_widget(self.whatsapp)
        accounts.add_widget(self.sip)
        layout.addWidget(accounts)

        # The catalogue owns the saved tool switches, wherever they are displayed.
        def tool_rows(group: str) -> dict[str, SettingRow]:
            return {
                entry.name: SettingRow(
                    entry.label, f"{entry.description} · {entry.name}", toggles[entry.name]
                )
                for entry in tool_catalog.CATALOG
                if entry.group == group
            }

        self.calls = PhoneSettings(settings, tool_rows("Calls"))
        layout.addWidget(self.calls)

        messages = SettingsSection("Messages")
        self.whatsapp_messages = SettingsToggle(
            "Allow WhatsApp messages", settings.get(WHATSAPP_MESSAGES) is True
        )
        self.whatsapp_messages.setObjectName(WHATSAPP_MESSAGES)
        messages.add_row(
            "Allow WhatsApp messages",
            "Approve each private text before sending. Replies stay in WhatsApp.",
            self.whatsapp_messages,
        )
        self.send = toggles[SEND]
        for row in tool_rows("Messages").values():
            messages.add_widget(row)
            row.setVisible(self.whatsapp_messages.isChecked())
            row.setEnabled(self.whatsapp_messages.isChecked())
            self.whatsapp_messages.toggled.connect(row.setVisible)
            self.whatsapp_messages.toggled.connect(row.setEnabled)
        layout.addWidget(messages)

        contacts = SettingsSection("Contacts", "Shared by calls and messages.")
        self.contacts = QTextEdit()
        self.contacts.setAcceptRichText(False)
        self.contacts.setFixedWidth(226)
        self.contacts.setFixedHeight(92)
        self.contacts.setObjectName("phone_contacts")
        self.contacts.setPlaceholderText("Marie = +15145550123\nReception = 101")
        self.contacts.setPlainText(settings.get("phone_contacts", ""))
        contacts.add_row(
            "Saved contacts",
            "One name = international number per line. Extensions work with SIP only.",
            self.contacts,
        )
        self.lookup = toggles[LOOKUP]
        for row in tool_rows("Contacts").values():
            contacts.add_widget(row)
        layout.addWidget(contacts)
        self._whatsapp_calls = self.calls.service_toggles["phone_whatsapp_enabled"]
        for toggle in (
            self.calls.enabled,
            self._whatsapp_calls,
            self.whatsapp_messages,
            self.send,
        ):
            toggle.toggled.connect(self._update_contact_access)
        self._update_contact_access()

    def _update_contact_access(self) -> None:
        calls = self.calls.enabled.isChecked() and self._whatsapp_calls.isChecked()
        messages = self.whatsapp_messages.isChecked() and self.send.isChecked()
        self.lookup.setEnabled(calls or messages)

    def get_settings(self) -> dict:
        return {
            **self.sip.get_settings(),
            **self.calls.get_settings(),
            WHATSAPP_MESSAGES: self.whatsapp_messages.isChecked(),
            "phone_contacts": self.contacts.toPlainText(),
        }
