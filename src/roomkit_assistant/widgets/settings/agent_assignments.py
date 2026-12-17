"""Show where an agent is used and edit existing assignments in the Settings draft."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import agent_whatsapp_permissions as wa
from roomkit_assistant.agent_assignments import Binding, bindings
from roomkit_assistant.agent_profiles import CONVERSATION, AgentProfile
from roomkit_assistant.settings import PHONE_INSTRUCTION_LIMIT
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingsSection,
    label,
    navigation_link,
)


class _Choice(QComboBox):
    def __init__(self, title: str) -> None:
        super().__init__()
        self.setAccessibleName(title)
        self.setProperty("settingsFormField", True)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        # Scrolling a long list must never switch a chat to another agent.
        event.ignore()


def _select(combo: QComboBox, key: str | None) -> None:
    index = 0 if key is None else combo.findData(key)
    if index < 0:
        combo.addItem("Missing agent", key)
        index = combo.count() - 1
    combo.setCurrentIndex(index)


class _ChatRow(QFrame):
    def __init__(self, target: wa.Assignment, title: str, detail: str) -> None:
        super().__init__()
        self.setObjectName("settingsRow")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(12)
        copy = QVBoxLayout()
        copy.setSpacing(3)
        caption = label(title, "settingsRowTitle")
        caption.setTextFormat(Qt.PlainText)
        caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.detail = label(detail, "settingsHint")
        self.original_detail = detail
        self.detail.setTextFormat(Qt.PlainText)
        copy.addWidget(caption)
        copy.addWidget(self.detail)
        layout.addLayout(copy, 5)
        self.choice = _Choice(f"Agent for {title}")
        caption.setBuddy(self.choice)
        layout.addWidget(self.choice, 5)
        self.open = navigation_link("Open →")
        self.open.setAccessibleName(f"Open WhatsApp settings for {title}")
        layout.addWidget(self.open)
        self.search_text = f"{title} {detail} {target.label}".casefold()


class AgentAssignments(QWidget):
    chat_requested = Signal(str)
    call_requested = Signal(str)
    change_requested = Signal(object, object)
    open_requested = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._active = ""
        self._profiles: dict[str, AgentProfile] = {}
        self._bindings: dict[wa.Assignment, Binding] = {}
        self._edited: set[wa.Assignment] = set()
        self.rows: dict[wa.Assignment, _ChatRow] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(20)
        defaults = SettingsSection(
            "Defaults",
            "Existing chats keep their agent. You can change the agent when approving a call.",
        )
        self.chat = _Choice("Default agent for new conversations")
        self.calls = _Choice("Default agent for outgoing calls")
        self.chat_default = QPushButton()
        self.make_default = QPushButton()
        for title, combo, button in (
            ("Chat and Live", self.chat, self.chat_default),
            ("Outgoing calls", self.calls, self.make_default),
        ):
            row = QWidget()
            row.setObjectName("settingsRow")
            fields = QHBoxLayout(row)
            fields.setContentsMargins(16, 10, 16, 10)
            fields.setSpacing(12)
            caption = label(title, "settingsRowTitle")
            caption.setBuddy(combo)
            fields.addWidget(caption, 3)
            fields.addWidget(combo, 4)
            button.setAutoDefault(False)
            button.setText("Use this agent")
            button.setMinimumWidth(button.sizeHint().width())
            fields.addWidget(button)
            defaults.add_widget(row)
        self.chat_default.clicked.connect(lambda: self.chat_requested.emit(self._active))
        self.make_default.clicked.connect(lambda: self.call_requested.emit(self._active))
        self.chat.currentIndexChanged.connect(
            lambda: self.chat_requested.emit(self.chat.currentData())
        )
        self.calls.currentIndexChanged.connect(
            lambda: self.call_requested.emit(self.calls.currentData())
        )
        layout.addWidget(defaults)
        self.whatsapp = QWidget()
        area = QVBoxLayout(self.whatsapp)
        area.setContentsMargins(0, 0, 0, 0)
        area.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("WhatsApp", "settingsSectionTitle"))
        head.addStretch()
        self.manage = navigation_link("WhatsApp settings →")
        self.manage.clicked.connect(lambda: self.open_requested.emit(None))
        head.addWidget(self.manage)
        area.addLayout(head)
        self.hint = label("", "settingsHint")
        area.addWidget(self.hint)
        self.controls = QWidget()
        filters = QHBoxLayout(self.controls)
        filters.setContentsMargins(0, 0, 0, 0)
        self.scope = _Choice("Show WhatsApp assignments")
        self.scope.addItems(["This agent", "All chats"])
        filters.addWidget(self.scope, 2)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search assignments")
        self.search.setPlaceholderText("Search chats or agents…")
        filters.addWidget(self.search, 3)
        area.addWidget(self.controls)
        self.problem = FeedbackLabel()
        area.addWidget(self.problem)
        self.card = QFrame()
        self.card.setObjectName("settingsCard")
        self.listing = QVBoxLayout(self.card)
        self.listing.setContentsMargins(0, 0, 0, 0)
        self.listing.setSpacing(0)
        area.addWidget(self.card)
        self.empty = label("", "settingsHint")
        area.addWidget(self.empty)
        self.scope.currentIndexChanged.connect(self._scope_changed)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.whatsapp)

    def defaults(
        self, profiles: dict[str, AgentProfile], active: str, chat: str, calls: str
    ) -> None:
        self._active = active
        self._profiles = profiles
        self.whatsapp.setVisible(active != CONVERSATION)
        for combo, key, button in (
            (self.chat, chat, self.chat_default),
            (self.calls, calls, self.make_default),
        ):
            with QSignalBlocker(combo):
                combo.clear()
                for profile in profiles.values():
                    combo.addItem(profile.name, profile.id)
                    if (
                        combo == self.calls
                        and len(profile.call_instructions.strip()) > PHONE_INSTRUCTION_LIMIT
                    ):
                        item = combo.model().item(combo.count() - 1)
                        item.setEnabled(False)
                        item.setToolTip("Shorten the outgoing call instructions first.")
                _select(combo, key)
            selected = key == active
            button.setText("Default" if selected else "Use this agent")
            button.setEnabled(
                not selected
                and active in profiles
                and (
                    combo != self.calls
                    or len(profiles[active].call_instructions.strip()) <= PHONE_INSTRUCTION_LIMIT
                )
            )

    def refresh(
        self, settings: dict, titles: Callable[[wa.Assignment], str] | None, *, reset: bool
    ) -> None:
        if self._active == CONVERSATION:
            return
        self.problem.set_status("")
        entries = bindings(settings)
        self._bindings = {b.target: b for b in entries}
        if reset:
            self._edited.clear()
            self.search.clear()
        if reset or list(self.rows) != list(self._bindings):
            for row in self.rows.values():
                self.listing.removeWidget(row)
                row.hide()
                row.deleteLater()
            self.rows.clear()
            for target in self._bindings:
                role = "Assistant" if target.slot.role(settings) == "assistant" else "Personal"
                title = titles(target) if titles and target.group else ""
                detail = f"{role} · {target.label}" if title else f"{role} account"
                row = _ChatRow(target, title or target.label, detail)
                row.open.clicked.connect(
                    lambda checked=False, t=target: self.open_requested.emit(t)
                )
                row.choice.currentIndexChanged.connect(lambda index, t=target: self._change(t))
                self.listing.addWidget(row)
                self.rows[target] = row
        self.controls.setVisible(bool(entries))
        notes = []
        if settings.get("whatsapp_enabled") is not True:
            notes.append("WhatsApp is off. Assignments stay saved until you turn it on.")
        if not entries:
            notes.append(
                "Enable chats and approve guests or groups in WhatsApp to assign an agent."
            )
        if any(b.target.role == wa.OWNER for b in entries):
            notes.append("Switching the owner’s agent clears saved chat memory.")
        if any(b.target.role == wa.GUEST for b in entries):
            notes.append("Individual guest choices take priority over the default.")
        if any(b.target.group and not (titles and titles(b.target)) for b in entries):
            notes.append("Open a group and select Load groups to see its name.")
        self.hint.setText(" ".join(notes))
        self.hint.setVisible(bool(notes))
        count = sum(b.effective == self._active for b in entries)
        with QSignalBlocker(self.scope):
            self.scope.setItemText(0, f"This agent ({count})")
            self.scope.setItemText(1, f"All chats ({len(entries)})")
            if reset:
                self.scope.setCurrentIndex(0 if count else 1)
        for target, binding in self._bindings.items():
            row = self.rows[target]
            combo = row.choice
            with QSignalBlocker(combo):
                combo.clear()
                if target.guest:
                    default = self._profiles.get(binding.default)
                    name = (
                        default.name
                        if default
                        else "Missing agent"
                        if binding.default
                        else "WhatsApp settings"
                    )
                    combo.addItem(f"Default · {name}", None)
                combo.addItem("WhatsApp settings", "")
                for profile in self._profiles.values():
                    if profile.id != CONVERSATION:
                        combo.addItem(profile.name, profile.id)
                _select(combo, binding.key)
                combo.setEnabled(not binding.blocked)
            if binding.blocked:
                row.detail.setText("Review in WhatsApp")
            elif target.role == wa.GUEST and not target.guest:
                followers = sum(b.target.slot == target.slot and b.key is None for b in entries)
                row.detail.setText(f"{followers} following · New approvals")
        self._filter()

    def _scope_changed(self) -> None:
        self._edited.clear()
        self._filter()

    def _filter(self) -> None:
        query = self.search.text().strip().casefold()
        visible = 0
        for target, row in self.rows.items():
            binding = self._bindings.get(target)
            if not binding:
                continue
            matches = (
                self.scope.currentIndex() == 1
                or binding.effective == self._active
                or target in self._edited
            )
            if (target.role != wa.GUEST or target.guest) and not binding.blocked:
                moved = (
                    self.scope.currentIndex() == 0
                    and target in self._edited
                    and binding.effective != self._active
                )
                row.detail.setText("Reassigned · Saved on close" if moved else row.original_detail)
            matches = matches and query in (
                row.search_text + " " + row.choice.currentText().casefold()
            )
            row.setVisible(matches)
            visible += int(matches)
        self.card.setVisible(bool(visible))
        self.empty.setVisible(bool(self.rows) and not visible)
        self.empty.setText(
            "No matching chats." if query else "Choose All chats to assign this agent."
        )

    def _change(self, target: wa.Assignment) -> None:
        self._edited.add(target)
        self.change_requested.emit(self._bindings[target], self.rows[target].choice.currentData())
