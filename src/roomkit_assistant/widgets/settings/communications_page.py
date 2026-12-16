"""Communications overview and its persistent WhatsApp detail view."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QTextEdit, QVBoxLayout, QWidget

from roomkit_assistant import tool_catalog, whatsapp_groups
from roomkit_assistant.message_backends import WHATSAPP_MESSAGES
from roomkit_assistant.message_tools import SEND
from roomkit_assistant.phone_contacts import LOOKUP
from roomkit_assistant.whatsapp_chat import SETTING as SELF_CHAT
from roomkit_assistant.widgets.settings.controls import (
    SettingRow,
    SettingsSection,
    SettingsTabs,
    SettingsToggle,
    label,
    navigation_link,
)
from roomkit_assistant.widgets.settings.phone_section import PhoneSettings
from roomkit_assistant.widgets.settings.sip_section import SipAccount
from roomkit_assistant.widgets.settings.whatsapp import WhatsAppLink, WhatsAppSelfChat
from roomkit_assistant.widgets.settings.whatsapp_access import WhatsAppAccess
from roomkit_assistant.widgets.settings.whatsapp_groups import WhatsAppGroups


def _layout(widget: QWidget) -> QVBoxLayout:
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(24)
    return layout


class CommunicationsPage(QWidget):
    detail_requested = Signal(bool)

    def __init__(self, settings: dict, toggles: dict[str, SettingsToggle]) -> None:
        super().__init__()
        layout = _layout(self)

        accounts = SettingsSection(
            "Accounts",
            "Call and message tools are unavailable in joined calls and background tasks.",
        )
        self.whatsapp_enabled = SettingsToggle(
            "Enable WhatsApp", settings.get("whatsapp_enabled") is True
        )
        self.whatsapp_enabled.setObjectName("whatsapp_enabled")
        whatsapp_row = QWidget()
        row = QHBoxLayout(whatsapp_row)
        row.setContentsMargins(20, 18, 20, 18)
        copy = QVBoxLayout()
        copy.setSpacing(4)
        copy.addWidget(label("WhatsApp", "settingsRowTitle"))
        copy.addWidget(
            label("Linked account, calls, private messages and group assistants.", "settingsHint")
        )
        self.configure = navigation_link("Configure WhatsApp →")
        self.configure.clicked.connect(lambda: self.detail_requested.emit(True))
        copy.addWidget(self.configure, 0, Qt.AlignLeft)
        row.addLayout(copy, 1)
        row.addWidget(self.whatsapp_enabled)
        accounts.add_widget(whatsapp_row)
        self.sip = SipAccount(settings)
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
        layout.addWidget(contacts)

        self.detail = QWidget()
        details = _layout(self.detail)
        header = QHBoxLayout()
        header.addWidget(label("WhatsApp", "settingsPageTitle"))
        self.back = navigation_link("← Back to Communications")
        self.back.clicked.connect(lambda: self.detail_requested.emit(False))
        header.addWidget(self.back, 0, Qt.AlignRight)
        details.addLayout(header)
        permissions = QWidget()
        account = _layout(permissions)
        self.groups = WhatsAppGroups(settings)
        self.views = SettingsTabs(
            [("Account & permissions", permissions), ("Groups", self.groups)]
        )
        details.addWidget(self.views)
        details.addStretch()

        connection = SettingsSection("Account and owner")
        self.whatsapp = WhatsAppLink()
        connection.add_widget(self.whatsapp)
        self.access = WhatsAppAccess(settings)
        connection.add_widget(self.access)
        self.whatsapp_calls = self.calls.service_toggles["phone_whatsapp_enabled"]
        connection.add_row(
            "Allow WhatsApp calls",
            "Requires a personal account and Allow phone calls in Communications.",
            self.whatsapp_calls,
        )
        account.addWidget(connection)
        messages = SettingsSection("Private messages")
        self.self_chat = WhatsAppSelfChat(settings)
        self.whatsapp.refreshed.connect(self.access.refresh)
        self.whatsapp.refreshed.connect(self.self_chat.refresh)
        self.whatsapp.refreshed.connect(self.groups.refresh)
        self.whatsapp.unlinked.connect(self._unlinked)
        self.whatsapp.new_link.connect(self.access.reset)
        messages.add_widget(self.self_chat)
        send_title = "Send WhatsApp messages to contacts"
        self.whatsapp_messages = SettingsToggle(
            send_title, settings.get(WHATSAPP_MESSAGES) is True
        )
        self.whatsapp_messages.setObjectName(WHATSAPP_MESSAGES)
        messages.add_row(
            send_title,
            "Approve each text to a contact before sending. Contact replies stay in WhatsApp.",
            self.whatsapp_messages,
        )
        self.send = toggles[SEND]
        for item in tool_rows("Messages").values():
            messages.add_widget(item)
            item.setVisible(self.whatsapp_messages.isChecked())
            item.setEnabled(self.whatsapp_messages.isChecked())
            self.whatsapp_messages.toggled.connect(item.setVisible)
            self.whatsapp_messages.toggled.connect(item.setEnabled)
        self.lookup = toggles[LOOKUP]
        for item in tool_rows("Contacts").values():
            messages.add_widget(item)
        self.private_messages = messages
        account.addWidget(messages)
        self.access.changed.connect(self._role_changed)
        self.configure.setVisible(self.whatsapp_enabled.isChecked())
        self.whatsapp_enabled.toggled.connect(self.configure.setVisible)
        for toggle in (
            self.whatsapp_enabled,
            self.calls.enabled,
            self.whatsapp_calls,
            self.whatsapp_messages,
            self.send,
        ):
            toggle.toggled.connect(self._update_contact_access)
        self._show_permissions(reset=not self.access.personal)

    def _role_changed(self) -> None:
        self.groups.set_access(self.access.raw)
        self._show_permissions(reset=True)
        self.whatsapp.refresh()

    def _show_permissions(self, *, reset: bool) -> None:
        if reset:
            self.whatsapp_calls.setChecked(False)
            self.whatsapp_messages.setChecked(False)
            self.self_chat.toggle.setChecked(False)
        self.whatsapp_calls.setEnabled(self.access.personal)
        self.private_messages.setVisible(self.access.personal)
        self._update_contact_access()

    def _unlinked(self) -> None:
        self.access.reset()
        self.groups.clear_account()

    def reveal_search_target(self, control: str) -> None:
        detail = control.startswith(
            (
                "communications.whatsapp.",
                "communications.access.",
                "communications.whatsapp_calls",
                "communications.whatsapp_messages",
                "communications.self_chat.",
                "communications.groups.",
            )
        )
        if detail:
            self.views.bar.setCurrentIndex(int(control.startswith("communications.groups.")))
        self.detail_requested.emit(detail and self.whatsapp_enabled.isChecked())

    @property
    def whatsapp_fallback(self) -> QWidget:
        if self.detail.isHidden():
            return self.whatsapp_enabled
        if self.views.bar.currentIndex() == 1:
            return self.groups.status
        return self.whatsapp.status

    def _update_contact_access(self) -> None:
        calls = self.calls.enabled.isChecked() and self.whatsapp_calls.isChecked()
        messages = self.whatsapp_messages.isChecked() and self.send.isChecked()
        self.lookup.setEnabled(
            self.access.personal and self.whatsapp_enabled.isChecked() and (calls or messages)
        )

    def get_settings(self) -> dict:
        return {
            **self.sip.get_settings(),
            **self.calls.get_settings(),
            **self.access.get_settings(),
            "whatsapp_enabled": self.whatsapp_enabled.isChecked(),
            whatsapp_groups.SETTING: self.groups.serialize(),
            WHATSAPP_MESSAGES: self.whatsapp_messages.isChecked(),
            SELF_CHAT: self.self_chat.grant,
            "phone_contacts": self.contacts.toPlainText(),
        }
