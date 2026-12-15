"""Shared, owner-only phone destination and approval dialog."""

from __future__ import annotations

import asyncio
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.phone_contacts import MAX_MATCHES, Contact, PhoneChoice, PhoneRequest
from roomkit_assistant.theme_live import themed_style

_ACTIONS = {
    "dial": ("Make a call", "Call"),
    "transfer": ("Transfer call", "Transfer"),
    "lookup": ("Find a contact", "Choose"),
    "send": ("Send a message", "Send"),
}


def _style(c: dict[str, str]) -> str:
    return f"""
        QLabel {{ background: transparent; }}
        QLabel#phone_title {{ font-size: 19px; font-weight: 600; }}
        QLabel#phone_service {{ color: {c["ACCENT_BRAND"]}; font-weight: 600; }}
        QLabel#phone_note {{ color: {c["TEXT_SECONDARY"]}; font-size: 13px; }}
        QPlainTextEdit#phone_goal {{ border: none; padding: 0; background: transparent; }}
        QFrame#phone_routes, QPushButton#phone_destination {{
            background: {c["BG_SECONDARY"]}; border: 2px solid transparent;
            border-radius: 12px; padding: 0;
        }}
        QPushButton#phone_destination:hover, QPushButton#phone_destination:focus {{
            border-color: {c["ACCENT_BRAND"]};
        }}
        QPushButton#phone_destination:pressed {{ background: {c["BG_TERTIARY"]}; }}
        QLabel#phone_name {{ font-weight: 600; font-size: 15px; }}
        QPushButton#phone_route, QLabel#phone_action {{
            background: {c["ACCENT_BRAND"]}; color: {c["BG_PRIMARY"]};
            border-radius: 8px; font-weight: 600; padding: 7px 13px;
        }}
        QPushButton#phone_route:hover, QPushButton#phone_route:focus {{
            background: {c["TEXT_PRIMARY"]};
        }}
    """


def _label(text: str, name: str = "") -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    return label


class PhoneDialog(QDialog):
    def __init__(self, request: PhoneRequest) -> None:
        super().__init__(QApplication.activeWindow())
        self.request = request
        self.choice: PhoneChoice | None = None
        title, self.verb = _ACTIONS[request.action]
        self.setWindowTitle(title)
        self.setObjectName("phone_dialog")
        self.setMinimumWidth(610 if len(request.routes) > 1 else 480)
        themed_style(self, _style)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 16)
        layout.setSpacing(12)
        header = QHBoxLayout()
        header.addWidget(_label(title, "phone_title"))
        header.addStretch()
        service = _label(request.service, "phone_service")
        service.setWordWrap(len(request.service) > 32)
        service.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        service.setToolTip(request.service)
        header.addWidget(service)
        layout.addLayout(header)
        if request.action == "send":
            preview = QPlainTextEdit()
            preview.setObjectName("message_preview")
            preview.setAccessibleName("Message to send")
            preview.setReadOnly(True)
            preview.setPlainText(request.message)
            preview.setFixedHeight(128)
            layout.addWidget(preview)
        elif request.goal and len(request.goal) <= 105 and "\n" not in request.goal:
            summary = _label(request.goal, "phone_goal")
            summary.setWordWrap(True)
            layout.addWidget(summary)
        elif request.goal:
            goal = QPlainTextEdit()
            goal.setObjectName("phone_goal")
            goal.setAccessibleName("Call goal")
            goal.setReadOnly(True)
            goal.setPlainText(request.goal)
            goal.setFixedHeight(90)
            layout.addWidget(goal)

        self.profile = QComboBox(self)
        self.profile.setVisible(len(request.profiles) > 1)
        if len(request.profiles) == 1:
            agent = request.profiles[0].name or "Conversation"
            layout.addWidget(_label(f"Phone agent · {agent}", "phone_note"))
        elif request.profiles:
            agents = QHBoxLayout()
            agents.addWidget(_label("Phone agent"))
            self.profile.setAccessibleName("Phone agent for this call")
            self.profile.setObjectName("phone_call_profile")
            self.profile.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            for profile in request.profiles:
                description = profile.name or "Conversation"
                if profile.provider:
                    description += f" · {profile.model} · {profile.voice}"
                self.profile.addItem(description)
            agents.addWidget(self.profile, 1)
            layout.addLayout(agents)

        self.search = QLineEdit(self)
        self.search.setVisible(request.fixed is None)
        self.search.setAccessibleName("Name or international number")
        self.search.setObjectName("phone_contact_search")
        self.search.setPlaceholderText("Search by name or enter a number with +country code")
        self.search.setClearButtonEnabled(True)
        if not request.fixed:
            self.search.setText(request.query)
            self.search.textChanged.connect(self.refresh)
            layout.addWidget(self.search)

        self.status = _label("", "phone_status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.results = QScrollArea()
        self.results.setWidgetResizable(True)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.hide()
        layout.addWidget(self.results)
        layout.addSpacing(3)
        if request.action != "transfer":
            note = _label(
                "Both sides of the call will be transcribed and shared with this conversation."
                if request.action == "dial"
                else "Choose a recipient to send once. Replies stay in the messaging app."
                if request.action == "send"
                else "Only you see these numbers. Choosing a contact does not place a call.",
                "phone_note",
            )
            note.setWordWrap(True)
            layout.addWidget(note)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        actions.rejected.connect(self.reject)
        cancel = actions.button(QDialogButtonBox.StandardButton.Cancel)
        cancel.setDefault(True)
        layout.addWidget(actions)
        self.unavailable = ""
        self.loading = any(source.load for source in request.sources)
        self.refresh()

    async def load_sources(self) -> None:
        ready = []
        for source in self.request.sources:
            if not source.available():
                continue
            if source.load:
                self.status.setText(f"Loading {source.label} contacts…")
                try:
                    await source.load()
                except (OSError, ValueError, RuntimeError, TimeoutError):
                    self.unavailable = f"Could not load {source.label} contacts. "
                    continue
            ready.append(source)
        self.request = replace(self.request, sources=tuple(ready))
        self.loading = False
        self.refresh()

    def refresh(self) -> None:
        if self.loading:
            if not self.status.text():
                self.status.setText("Finding contacts…")
            return
        matches = self.request.matches(self.search.text())
        message = self.unavailable
        if not matches:
            message += "Try another name or enter an international number starting with +."
        elif len(matches) == MAX_MATCHES:
            message += f"Showing {MAX_MATCHES} numbers. Type more to narrow the list."
        self.status.setText(message)
        self.status.setVisible(bool(message))
        rows = QWidget()
        layout = QVBoxLayout(rows)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        for contact in matches:
            layout.addWidget(self._row(contact))
        layout.addStretch()
        self.results.setWidget(rows)
        self.results.setFixedHeight(74 * min(4, len(matches)))
        self.results.setVisible(bool(matches))
        self.adjustSize()

    def _row(self, contact: Contact) -> QWidget:
        # Never make the row itself dial when two services are available.
        multiple = len(self.request.routes) > 1
        card: QWidget
        if multiple:
            card = QFrame()
            card.setObjectName("phone_routes")
        else:
            button = QPushButton()
            button.setAutoDefault(False)
            button.setObjectName("phone_destination")
            button.setAccessibleName(f"{self.verb} {contact.name} {contact.number}")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            service = self.request.routes[0] if self.request.routes else None
            button.clicked.connect(lambda: self._choose(contact, service))
            card = button
        card.setToolTip(contact.name or contact.number)
        card.setFixedHeight(68)
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 8, 14, 8)
        identity = QVBoxLayout()
        identity.setSpacing(2)
        name = _label(contact.name or contact.number, "phone_name")
        name.setText(name.fontMetrics().elidedText(name.text(), Qt.TextElideMode.ElideRight, 250))
        identity.addWidget(name)
        if contact.name:
            source = f"  ·  {contact.source.label}" if contact.source else ""
            identity.addWidget(_label(contact.number + source))
        row.addLayout(identity, 1)
        if multiple:
            for route in self.request.routes:
                if not contact.valid(extensions=route == "sip"):
                    continue
                title = self.request.route_titles.get(
                    route, "SIP" if route == "sip" else "WhatsApp"
                )
                call = QPushButton(f"{self.verb} via {title}")
                call.setObjectName("phone_route")
                call.setAutoDefault(False)
                call.setAccessibleName(f"{self.verb} {contact.name} {contact.number} via {title}")
                call.setCursor(Qt.CursorShape.PointingHandCursor)
                call.clicked.connect(lambda checked=False, key=route: self._choose(contact, key))
                row.addWidget(call)
        else:
            row.addWidget(_label(self.verb, "phone_action"), 0, Qt.AlignmentFlag.AlignVCenter)
            for label in card.findChildren(QLabel):
                label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        return card

    def _choose(self, contact: Contact, service: str | None) -> None:
        if self.choice is not None:
            return
        profiles = self.request.profiles
        profile = profiles[max(0, self.profile.currentIndex())] if profiles else None
        self.choice = PhoneChoice(contact, profile, service)
        self.accept()


async def choose_destination(request: PhoneRequest) -> PhoneChoice | None:
    if QApplication.instance() is None:
        return None
    dialog = PhoneDialog(request)
    decision: asyncio.Future[int] = asyncio.get_running_loop().create_future()
    dialog.finished.connect(lambda code: None if decision.done() else decision.set_result(code))
    dialog.open()
    loading = asyncio.create_task(dialog.load_sources()) if dialog.loading else None
    try:
        async with asyncio.timeout(120 if loading else 45):
            if await decision == QDialog.DialogCode.Accepted.value:
                return dialog.choice
    except TimeoutError:
        pass
    finally:
        dialog.close()
        if loading:
            loading.cancel()
            await asyncio.gather(loading, return_exceptions=True)
        dialog.deleteLater()
    return None
