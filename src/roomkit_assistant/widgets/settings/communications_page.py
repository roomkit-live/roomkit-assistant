"""Communications overview and its persistent WhatsApp detail view."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QTextEdit, QVBoxLayout, QWidget

from roomkit_assistant import (
    agent_whatsapp_permissions as wa,
)
from roomkit_assistant import (
    phone_tools,
    tool_catalog,
    whatsapp_agents,
    whatsapp_groups,
    whatsapp_guests,
)
from roomkit_assistant.message_backends import WHATSAPP_MESSAGES
from roomkit_assistant.message_tools import SEND
from roomkit_assistant.phone_contacts import LOOKUP
from roomkit_assistant.whatsapp_access import account_key
from roomkit_assistant.whatsapp_accounts import CALLS, Slot
from roomkit_assistant.whatsapp_chat import SETTING as SELF_CHAT
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingRow,
    SettingsSection,
    SettingsTabs,
    SettingsToggle,
    label,
    navigation_link,
)
from roomkit_assistant.widgets.settings.integration_controls import DetailStack
from roomkit_assistant.widgets.settings.phone_section import PhoneSettings
from roomkit_assistant.widgets.settings.sip_section import SipAccount
from roomkit_assistant.widgets.settings.whatsapp import WhatsAppLink, WhatsAppSelfChat
from roomkit_assistant.widgets.settings.whatsapp_access import WhatsAppAccess
from roomkit_assistant.widgets.settings.whatsapp_groups import WhatsAppGroups
from roomkit_assistant.widgets.settings.whatsapp_guest_permissions import GuestPermissionsEditor
from roomkit_assistant.widgets.settings.whatsapp_guests import WhatsAppGuests
from roomkit_assistant.widgets.settings.whatsapp_owner import OwnerChatSettings


def _layout(widget: QWidget) -> QVBoxLayout:
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(24)
    return layout


@dataclass
class _Account:
    access: WhatsAppAccess
    groups: WhatsAppGroups
    guests: WhatsAppGuests
    notes: WhatsAppSelfChat
    calls: bool
    messages: bool

    def settings(self) -> dict:
        return self.access.slot.store(
            {
                **self.access.get_settings(),
                whatsapp_groups.SETTING: self.groups.serialize(),
                whatsapp_guests.SETTING: self.guests.serialize(),
                SELF_CHAT: self.notes.grant,
                CALLS: self.calls,
                WHATSAPP_MESSAGES: self.messages,
            }
        )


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
            label("Personal and assistant accounts, calls, messages and groups.", "settingsHint")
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
        selector = QHBoxLayout()
        self.accounts = QComboBox()
        self.accounts.setAccessibleName("WhatsApp account to configure")
        self.accounts.setProperty("settingsFormField", True)
        self.accounts.currentIndexChanged.connect(self._choose_account)
        self.add_account = QPushButton("Add account…")
        self.add_account.setAutoDefault(False)
        self.add_account.clicked.connect(self._add_account)
        selector.addWidget(self.accounts, 1)
        selector.addWidget(self.add_account)
        details.addLayout(selector)
        self.routing = FeedbackLabel()
        details.addWidget(self.routing)
        permissions = QWidget()
        account = _layout(permissions)
        self._access_stack = DetailStack()
        self._groups_stack = DetailStack()
        self._guests_stack = DetailStack()
        self._notes_stack = DetailStack()
        self._accounts: dict[Slot, _Account] = {}
        for slot in Slot:
            scoped = slot.scoped(settings)
            entry = _Account(
                WhatsAppAccess(scoped, slot),
                WhatsAppGroups(scoped, slot),
                WhatsAppGuests(settings, slot),
                WhatsAppSelfChat(scoped, slot),
                scoped.get(CALLS, slot is Slot.PRIMARY) is True,
                scoped.get(WHATSAPP_MESSAGES) is True,
            )
            self._accounts[slot] = entry
            self._access_stack.addWidget(entry.access)
            self._groups_stack.addWidget(entry.groups)
            self._guests_stack.addWidget(entry.guests)
            self._notes_stack.addWidget(entry.notes)
            entry.access.changed.connect(self._role_changed)
            entry.guests.waiting_changed.connect(self._guest_count)
        self.agent_pickers = [
            picker
            for account_entry in self._accounts.values()
            for picker in (
                account_entry.access.private_chat.agent,
                account_entry.groups.agent,
                account_entry.guests.agent,
                account_entry.guests.permissions.agent,
            )
        ]
        profiles = whatsapp_agents.profiles(settings.get("agent_profiles", ""))
        for picker in self.agent_pickers:
            picker.set_profiles(profiles)
        self._slot = Slot.PRIMARY
        self._activate(self._slot)
        self.views = SettingsTabs(
            [
                ("Account & permissions", permissions),
                ("Groups", self._groups_stack),
                ("Guests", self._guests_stack),
            ]
        )
        details.addWidget(self.views)
        details.addStretch()

        connection = SettingsSection("Account and owner")
        self.whatsapp = WhatsAppLink()
        connection.add_widget(self.whatsapp)
        connection.add_widget(self._access_stack)
        self.whatsapp_calls = self.calls.service_toggles[CALLS]
        self.whatsapp_calls_row = SettingRow(
            "Allow WhatsApp calls",
            "Requires a personal account and Allow phone calls in Communications.",
            self.whatsapp_calls,
        )
        connection.add_widget(self.whatsapp_calls_row)
        account.addWidget(connection)
        messages = SettingsSection("Private messages")
        self.whatsapp.refreshed.connect(self._refreshed)
        self.whatsapp.unlinked.connect(self._unlinked)
        self.whatsapp.new_link.connect(self._new_link)
        self.whatsapp.cancelled.connect(self._select_remaining)
        messages.add_widget(self._notes_stack)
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

    def _activate(self, slot: Slot) -> None:
        self._slot = slot
        entry = self._accounts[slot]
        self.access, self.groups, self.self_chat = entry.access, entry.groups, entry.notes
        self.guests = entry.guests
        for stack in (
            self._access_stack,
            self._groups_stack,
            self._guests_stack,
            self._notes_stack,
        ):
            stack.setCurrentIndex(int(slot is Slot.SECOND))

    def _save_active(self) -> None:
        entry = self._accounts[self._slot]
        entry.calls = self.access.personal and self.whatsapp_calls.isChecked()
        entry.messages = self.access.personal and self.whatsapp_messages.isChecked()

    def refresh_accounts(self) -> None:
        self.whatsapp.refresh()
        self._select_remaining()

    def _select_remaining(self) -> None:
        if not self.whatsapp.linked and self.accounts.count() > 1:
            self._switch(self._slot.other)

    def _choose_account(self, index: int) -> None:
        slot = self.accounts.itemData(index)
        if isinstance(slot, Slot) and slot != self._slot:
            self._switch(slot)

    def _switch(self, slot: Slot) -> None:
        self._save_active()
        self._activate(slot)
        entry = self._accounts[slot]
        self.whatsapp.slot = slot
        self.whatsapp_calls.setChecked(entry.calls)
        self.whatsapp_messages.setChecked(entry.messages)
        self._show_permissions(reset=not self.access.personal)
        self.whatsapp.refresh()

    def _add_account(self) -> None:
        self.views.bar.setCurrentIndex(0)
        self._switch(self._slot.other)
        if not self.whatsapp.linked:
            self.whatsapp.button.click()

    def _new_link(self, key: str) -> None:
        try:
            peer = self._slot.other.device()
        except phone_tools.PhoneSetupError:
            self.access.reset()
            return
        if key and key == account_key(peer):
            self.access.reset()
            return
        self.access.assign(key, self.whatsapp.suggested_role)

    def _refreshed(self, device: Any) -> None:
        self.access.refresh(device)
        self.self_chat.refresh(device)
        self.groups.refresh(device)
        self.guests.refresh(self.access.access, device)
        other = self._accounts[self._slot.other]
        try:
            peer = self._slot.other.device()
        except phone_tools.PhoneSetupError:
            peer = None
        self.groups.reserve(other.groups.active_keys())
        peer_key = account_key(peer)
        current = account_key(device)
        peer_role = other.access.role.currentData() if peer_key else ""
        self.whatsapp.suggested_role = {"assistant": "personal", "personal": "assistant"}.get(
            peer_role, ""
        )
        duplicate = bool(current and current == peer_key)
        self.access.restrict_role(peer_role, duplicate)
        self._update_selector(device, peer)
        role = self.access.role.currentData()
        self.add_account.setVisible(bool(current and not peer_key and role))
        self.add_account.setText(
            "Add personal account…" if role == "assistant" else "Add assistant account…"
        )
        if duplicate:
            self.routing.set_status(
                "Same number linked twice. Unlink the duplicate before adding a different number.",
                "error",
            )
        elif current and peer_key:
            self._describe_pair(peer, peer_role, current)
        elif peer_key:
            self.routing.set_status(
                "Scan with a different phone number. Your first account stays linked."
            )
        elif current and role == "assistant":
            self.routing.set_status(
                "Verifying your number lets you use the assistant. Link it to send as yourself."
            )
        elif current and role == "personal":
            self.routing.set_status(
                "Add a separate assistant number for group replies and private alerts."
            )
        elif current:
            self.routing.set_status("Choose a role for this number to finish setup.")
        else:
            self.routing.set_status(
                "Link a personal account or a dedicated assistant. You can add the other later."
            )

    def _describe_pair(self, peer: Any, peer_role: str, current: str) -> None:
        role = self.access.role.currentData()
        if not role or not peer_role or role == peer_role:
            self.routing.set_status(
                "Choose one personal account and one dedicated assistant.", "error"
            )
            return
        assistant = self.access if role == "assistant" else self._accounts[self._slot.other].access
        owner = assistant.access.owner if assistant.access else None
        personal = current if role == "personal" else account_key(peer)
        if owner and owner.phone and owner.phone != personal:
            self.routing.set_status(
                f"The verified owner ••••{owner.suffix} differs from the personal account. "
                "Alerts still go to the verified owner.",
                "error",
            )
            return
        other = "Personal" if peer_role == "personal" else "Assistant"
        self.routing.set_status(
            f"{other} ••••{peer.account[-4:]} is also linked. One account can reply per group."
        )

    def _update_selector(self, device: Any, peer: Any) -> None:
        names = {"personal": "Personal", "assistant": "Assistant", "": "Choose a role"}
        with QSignalBlocker(self.accounts):
            self.accounts.clear()
            for slot in Slot:
                linked = device if slot == self._slot else peer
                entry = self._accounts[slot]
                if account_key(linked):
                    kind = names[entry.access.role.currentData()]
                    suffix = linked.account[-4:]
                    self.accounts.addItem(f"{kind}   ·   ••••{suffix}", slot)
                elif slot == self._slot:
                    self.accounts.addItem("Link WhatsApp", slot)
                if slot is self._slot:
                    self.accounts.setCurrentIndex(self.accounts.count() - 1)
        self.accounts.setEnabled(self.accounts.count() > 1)

    def _guest_count(self, count: int) -> None:
        if self.sender() is self.guests:
            self.views.bar.setTabText(2, f"Guests ({count})" if count else "Guests")

    def _role_changed(self) -> None:
        self.groups.set_access(self.access.raw)
        self._show_permissions(reset=True)
        self.whatsapp.refresh()

    def _show_permissions(self, *, reset: bool) -> None:
        if reset:
            self.whatsapp_calls.setChecked(False)
            self.whatsapp_messages.setChecked(False)
            self.self_chat.toggle.setChecked(False)
        dedicated = bool(self.access.access and self.access.access.role == "assistant")
        if not dedicated and self.views.bar.currentIndex() == 2:
            self.views.bar.setCurrentIndex(0)
        self.views.bar.setTabVisible(2, dedicated)
        self.whatsapp_calls_row.setVisible(self.access.personal)
        self.whatsapp_calls.setEnabled(self.access.personal)
        self.private_messages.setVisible(self.access.personal)
        self._update_contact_access()

    def _unlinked(self) -> None:
        self.access.reset()
        self.groups.clear_account()

    def reveal_search_target(self, control: str) -> None:
        personal = control.startswith(
            (
                "communications.whatsapp_calls",
                "communications.whatsapp_messages",
                "communications.self_chat.",
            )
        )
        detail = personal or control.startswith(
            (
                "communications.whatsapp.",
                "communications.access.",
                "communications.groups.",
                "communications.guests.",
            )
        )
        if detail and self.whatsapp_enabled.isChecked():
            other = self._accounts[self._slot.other].access
            guests = control.startswith("communications.guests.")
            owner_chat = control.startswith("communications.access.private_chat.")
            if (guests or owner_chat) and other.access and other.access.role == "assistant":
                self._switch(self._slot.other)
            if personal and not self.access.personal and other.personal:
                self._switch(self._slot.other)
            if guests and self.views.bar.isTabVisible(2):
                self.views.bar.setCurrentIndex(2)
            else:
                self.views.bar.setCurrentIndex(int(control.startswith("communications.groups.")))
        self.detail_requested.emit(detail and self.whatsapp_enabled.isChecked())

    @property
    def whatsapp_fallback(self) -> QWidget:
        if self.detail.isHidden():
            return self.whatsapp_enabled
        if self.views.bar.currentIndex() == 1:
            return self.groups.status
        if self.views.bar.currentIndex() == 2:
            return self.guests.status
        return self.whatsapp.status

    def open_assignment(self, assignment: wa.Assignment | None, key: str) -> QWidget:
        """Navigate to the exact draft, never a different guest in the same list position."""
        if not self.whatsapp_enabled.isChecked():
            return self.whatsapp_enabled
        if assignment and assignment.slot != self._slot:
            self._switch(assignment.slot)
        self.detail_requested.emit(True)
        if not assignment or assignment.slot != self._slot:
            self.views.bar.setCurrentIndex(0)
            return self.accounts
        if assignment.role == wa.GROUP:
            self.views.bar.setCurrentIndex(1)
            if not self.groups.reveal_approved(assignment.group):
                return self.groups.load
            if key == "agent_id":
                return self.groups.agent.choice
            if key == "voice_notes" and not self.groups.replies.isChecked():
                return self.groups.replies
            return getattr(self.groups, key, self.groups.choice)
        chat: GuestPermissionsEditor | OwnerChatSettings
        if assignment.role == wa.GUEST:
            if not self.views.bar.isTabVisible(2):
                return self.accounts
            self.views.bar.setCurrentIndex(2)
            if assignment.guest is None:
                return self.guests.agent.choice
            guests = self.guests.approved
            index = next(
                (i for i in range(guests.count()) if guests.itemData(i) == assignment.guest), -1
            )
            if index < 0:
                return self.guests.approved
            self.guests.approved.setCurrentIndex(index)
            chat = self.guests.permissions
        else:
            self.views.bar.setCurrentIndex(0)
            chat = self.access.private_chat
        if key in ("call_search", "call_text") and not chat.incoming_calls.isChecked():
            return chat.incoming_calls
        return getattr(chat, "web_search" if key == "call_search" else key, chat.agent.choice)

    def _update_contact_access(self) -> None:
        calls = self.calls.enabled.isChecked() and self.whatsapp_calls.isChecked()
        messages = self.whatsapp_messages.isChecked() and self.send.isChecked()
        self.lookup.setEnabled(
            self.access.personal and self.whatsapp_enabled.isChecked() and (calls or messages)
        )

    def group_title(self, target: wa.Assignment) -> str:
        return self._accounts[target.slot].groups.approved_title(target.group)

    def set_agent(self, target: wa.Assignment, key: str | None) -> None:
        """Update a validated assignment without switching the visible account or guest."""
        entry = self._accounts[target.slot]
        if target.group:
            entry.groups.set_agent(target.group, key or "")
        elif target.guest:
            entry.guests.permissions.set_agent(target.guest, key)
        else:
            picker = (
                entry.access.private_chat.agent if target.role == wa.OWNER else entry.guests.agent
            )
            picker.select(key)
            picker.changed.emit()

    def agent_assignments(self) -> dict:
        settings = {
            key: value
            for entry in self._accounts.values()
            for key, value in entry.settings().items()
        }
        settings["whatsapp_enabled"] = self.whatsapp_enabled.isChecked()
        return settings

    def get_settings(self) -> dict:
        self._save_active()
        return {
            **self.sip.get_settings(),
            **self.calls.get_settings(),
            **self._accounts[Slot.PRIMARY].settings(),
            **self._accounts[Slot.SECOND].settings(),
            "whatsapp_enabled": self.whatsapp_enabled.isChecked(),
            "phone_contacts": self.contacts.toPlainText(),
        }
