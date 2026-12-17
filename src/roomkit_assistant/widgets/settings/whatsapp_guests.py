"""Review direct chat requests and manage one dedicated assistant's guest list."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSignalBlocker, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout, QWidget

from roomkit_assistant import whatsapp_chat, whatsapp_guests
from roomkit_assistant.whatsapp_access import Access, Identity, Sender, account_key
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    SettingsToggle,
)
from roomkit_assistant.widgets.settings.whatsapp_agent import WhatsAppAgentPicker
from roomkit_assistant.widgets.settings.whatsapp_guest_permissions import GuestPermissionsEditor


def _row(*controls: QWidget) -> QWidget:
    widget = QWidget()
    row = QHBoxLayout(widget)
    row.setContentsMargins(20, 15, 20, 15)
    row.setSpacing(10)
    for index, control in enumerate(controls):
        if isinstance(control, QPushButton):
            control.setAutoDefault(False)
        else:
            control.setProperty("settingsFormField", True)
        row.addWidget(control, int(index == 0))
    return widget


class WhatsAppGuests(QWidget):
    waiting_changed = Signal(int)

    def __init__(self, settings: dict, slot: Slot) -> None:
        super().__init__()
        self.slot = slot
        self._access = Access.read(slot.raw(settings))
        policy = whatsapp_guests.Guests.read(
            settings.get(slot.key(whatsapp_guests.SETTING)), self._access
        )
        self._approved = list(policy.approved) if policy else []
        self._pending: dict[Identity, Sender] = {}
        self._reviewed: Identity | None = None
        self._ready = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(20)

        self.status = FeedbackLabel()
        layout.addWidget(self.status)
        self.hangup = QPushButton("Hang up guest call")
        self.hangup.setAutoDefault(False)
        self.hangup.clicked.connect(self._hangup)
        self.hangup.hide()
        layout.addWidget(self.hangup)
        self.people = SettingsSection(
            "Approved guests",
            "For numbers added here, click Done to grant access and send a welcome. "
            "Select a guest below to manage their permissions. No guest has access to "
            "your private history, desktop tools or groups.",
        )
        self.number = QLineEdit()
        self.number.setPlaceholderText("International number, e.g. +14165550123")
        self.number.setAccessibleName("Guest WhatsApp number")
        self.number.setMaxLength(32)
        self.add = QPushButton("Allow number")
        self.add.clicked.connect(self._add)
        self.people.add_widget(_row(self.number, self.add))
        self.approved = QComboBox()
        self.approved.setAccessibleName("Approved WhatsApp guests")
        self.remove = QPushButton("Remove")
        self.remove.clicked.connect(self._remove)
        self.people.add_widget(_row(self.approved, self.remove))
        layout.addWidget(self.people)
        self.feedback = FeedbackLabel()
        layout.addWidget(self.feedback)

        self.permissions = GuestPermissionsEditor(policy)
        self.approved.currentIndexChanged.connect(self._select_guest)
        layout.addWidget(self.permissions)

        self.invitations = SettingsSection(
            "Access requests",
            "Ask someone to send !access privately to this number. Check their WhatsApp number "
            "or ID before approval. Approve grants text access and sends a welcome immediately. "
            "Requests expire after an hour or when Assistant quits.",
        )
        self.requests = SettingsToggle("Accept access requests", bool(policy and policy.requests))
        self.requests.setObjectName(slot.key(whatsapp_guests.SETTING))
        self.invitations.add_row(
            "Accept access requests",
            "Unapproved senders receive no reply. Turning this off keeps approved guests.",
            self.requests,
        )
        self.notify_requests = SettingsToggle(
            "Notify me about new requests", policy.notify_requests if policy else True
        )
        self.notify_requests.setObjectName(slot.key("whatsapp_notify_requests"))
        self.invitations.add_row(
            "Notify me about new requests",
            "Show a desktop notification without names or numbers. Click it to review requests.",
            self.notify_requests,
        )
        self.pending = QComboBox()
        self.pending.setAccessibleName("Pending WhatsApp requests")
        self.allow = QPushButton("Approve")
        self.allow.clicked.connect(self._allow)
        self.dismiss = QPushButton("Dismiss")
        self.dismiss.clicked.connect(self._dismiss)
        self.review = _row(self.pending, self.allow, self.dismiss)
        self.invitations.add_widget(self.review)
        self.requests.toggled.connect(self._update)
        self.pending.currentIndexChanged.connect(self._selected)
        layout.insertWidget(2, self.invitations)

        self.profile = SettingsSection("All guest conversations")
        self.agent = WhatsAppAgentPicker("guests", policy.agent_id if policy else "")
        self.profile.add_widget(self.agent)
        self.agent.changed.connect(self._default_agent)
        self._default_agent()
        self.name = QLineEdit()
        self.name.setPlaceholderText("Assistant")
        self.name.setMaxLength(40)
        self.name.setFixedWidth(180)
        if policy:
            self.name.setText(policy.name)
        self.profile.add_row(
            "Assistant name", "Used when no profile is selected for a guest.", self.name
        )
        self.typing = SettingsToggle("Typing indicator", policy.typing if policy else True)
        self.profile.add_row(
            "Typing indicator", "Show guests when a reply is being prepared.", self.typing
        )
        layout.insertWidget(3, self.profile)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._update)
        self._list()

    @property
    def _grant(self) -> str:
        return self._access.guest_grant if self._access else ""

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        self._update()
        self.timer.start(1000)

    def hideEvent(self, event: Any) -> None:  # noqa: N802
        self.timer.stop()
        self._fill({})
        super().hideEvent(event)

    def refresh(self, access: Access | None, device: Any) -> None:
        changed = self._grant != (access.guest_grant if access else "")
        self._access = access
        self._ready = bool(access and self._grant and access.account == account_key(device))
        if changed:
            self._reviewed = None
            self._approved.clear()
            self.permissions.forget()
            self.agent.select("")
            self._default_agent()
            self._list()
            self.name.clear()
            self.number.clear()
            self.feedback.set_status("")
            self.requests.setChecked(False)
            self.notify_requests.setChecked(True)
            self.typing.setChecked(True)
        self._update()

    def _default_agent(self) -> None:
        self.permissions.agent.set_default(self.agent.key or "")

    def _select_guest(self) -> None:
        self.permissions.select(self.approved.currentData())

    def _hangup(self) -> None:
        service = whatsapp_chat.chat_service().for_slot(self.slot)
        if service.on_guest_call:
            service.hangup()

    def _list(self) -> None:
        self.approved.clear()
        for guest in self._approved:
            prefix = "WhatsApp" if guest.phone else "WhatsApp ID"
            label = f"{prefix}  ·  ••••{guest.suffix}"
            if sum(other.suffix == guest.suffix for other in self._approved) > 1:
                label += "  ·  " + (guest.phone or guest.lid or "")[:6]
            self.approved.addItem(label, guest)
        if not self._approved:
            self.approved.addItem("No approved guests")
        self.approved.setEnabled(bool(self._approved))
        self.remove.setEnabled(bool(self._approved))

    def review_requests(self) -> None:
        self._update()
        # Item zero is the placeholder. Never guess between multiple senders.
        self.pending.setCurrentIndex(1 if self.pending.count() == 2 else 0)

    def _selected(self) -> None:
        selected = self.pending.currentData() is not None
        self.allow.setEnabled(selected)
        self.dismiss.setEnabled(selected)

    def _fill(self, pending: dict[Identity, Sender]) -> None:
        if self._pending == pending and self.pending.count():
            return
        selected = self.pending.currentData()
        self._pending = pending
        with QSignalBlocker(self.pending):
            self.pending.clear()
            self.pending.addItem(
                f"Choose a request ({len(pending)})" if pending else "No requests"
            )
            for guest, sender in pending.items():
                self.pending.addItem(sender.number or f"WhatsApp ID · {sender.lid}", guest)
                if selected == guest:
                    self.pending.setCurrentIndex(self.pending.count() - 1)
        self._selected()

    def _update(self) -> None:
        service = whatsapp_chat.chat_service().for_slot(self.slot)
        accepting = self.requests.isChecked()
        self.review.setVisible(accepting)
        self.number.setEnabled(self._ready)
        self.hangup.setVisible(service.on_guest_call)
        self.permissions.setEnabled(self._ready)
        self.add.setEnabled(self._ready)
        self.requests.setEnabled(self._ready or accepting)
        self.notify_requests.setEnabled(self._ready and accepting)
        self.profile.setVisible(accepting or bool(self._approved))
        pending = service.requests.pending(self._grant) if self._ready and accepting else {}
        waiting = {
            g: s for g, s in pending.items() if not any(g.overlaps(a) for a in self._approved)
        }
        self.waiting_changed.emit(len(waiting))
        if self.isVisible():
            self._fill(waiting)
        if not self._ready:
            text = "Link this assistant and verify your number under Account & permissions first."
        elif accepting or self._approved:
            text = service.guest_status or "Close Settings to start listening."
        else:
            text = "Guests have no private access. Add a number or enable requests below."
        if text != self.status.text():
            self.status.set_status(text)
        if self._reviewed:
            result = service.welcomes.guest_updates.get((self._grant, self._reviewed))
            if result:
                feedback = f"Approved ••••{self._reviewed.suffix}. {result}"
                if feedback != self.feedback.text():
                    self.feedback.set_status(feedback)

    def _approve(self, sender: Sender, *, request: bool = False) -> bool:
        self._reviewed = None
        guest = Identity.from_sender(sender)
        if (
            not self._ready
            or not self._access
            or not whatsapp_guests.eligible(self._access, guest)
        ):
            self.feedback.set_status(
                "Choose a different number from the owner and assistant.", "error"
            )
            return False
        if any(guest.overlaps(other) for other in self._approved):
            self.feedback.set_status("This person is already approved.", "error")
            return False
        if len(self._approved) >= whatsapp_guests.MAX_GUESTS:
            self.feedback.set_status("Remove a guest to make room for another.", "error")
            return False
        service = whatsapp_chat.chat_service().for_slot(self.slot)
        if request:
            if not service.approve_request(self._grant, guest):
                self.feedback.set_status(
                    "Could not approve this request. Check the link and current guest list.",
                    "error",
                )
                self._update()
                return False
            self._reviewed = guest
        else:
            service.welcomes.stage(self._grant, guest, sender)
            self.feedback.set_status(
                f"Click Done to approve ••••{guest.suffix} and send a private welcome."
            )
        self._approved.append(guest)
        self._list()
        self.approved.setCurrentIndex(len(self._approved) - 1)
        self._update()
        return True

    def _add(self) -> None:
        self._reviewed = None
        sender = Sender.from_number(self.number.text())
        if not sender:
            self.feedback.set_status("Include + and the country code.", "error")
            return
        if self._approve(sender):
            self.number.clear()

    def _remove(self) -> None:
        guest = self.approved.currentData()
        if guest in self._approved:
            self._reviewed = None
            self._approved.remove(guest)
            self.permissions.forget(guest)
            service = whatsapp_chat.chat_service().for_slot(self.slot)
            service.welcomes.discard(self._grant, guest)
            self._list()
            self.feedback.set_status(f"Click Done to remove access for ••••{guest.suffix}.")
            self._update()

    def _allow(self) -> None:
        guest = self.pending.currentData()
        waiting = whatsapp_chat.chat_service().for_slot(self.slot).requests
        sender = waiting.pending(self._grant).get(guest)
        if self.requests.isChecked() and sender:
            self._approve(sender, request=True)
        else:
            self._reviewed = None
            self.feedback.set_status("This request is no longer available.", "error")
            self._update()

    def _dismiss(self) -> None:
        guest = self.pending.currentData()
        if guest:
            whatsapp_chat.chat_service().for_slot(self.slot).requests.dismiss(self._grant, guest)
            self._update()

    def serialize(self) -> str:
        if not self._grant or not (self._approved or self.requests.isChecked()):
            return "{}"
        return whatsapp_guests.Guests(
            grant=self._grant,
            agent_id=self.agent.key or "",
            requests=self.requests.isChecked(),
            notify_requests=self.notify_requests.isChecked(),
            approved=tuple(self._approved),
            permissions=self.permissions.values(self._approved),
            name=" ".join(self.name.text().split()) or "Assistant",
            typing=self.typing.isChecked(),
        ).model_dump_json()
