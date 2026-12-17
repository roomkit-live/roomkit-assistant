"""Memory limits for one agent, with the effective local settings shown alongside."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from roomkit_assistant.agent_profiles import CONVERSATION, AgentMemory, AgentProfile
from roomkit_assistant.memory import memory_active
from roomkit_assistant.whatsapp_access import OWNER_CHAT, Access, OwnerChat
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.widgets.settings.controls import (
    SettingsChoice,
    SettingsSection,
    label,
    navigation_link,
)


class _Option(QWidget):
    changed = Signal()

    def __init__(self, title: str, options: list[tuple[str, str]]) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(16)
        copy = QVBoxLayout()
        copy.setSpacing(4)
        caption = label(title, "settingsRowTitle")
        copy.addWidget(caption)
        self.hint = label("", "settingsHint")
        copy.addWidget(self.hint)
        layout.addLayout(copy, 1)
        self.choice = SettingsChoice(title)
        self.choice.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        caption.setBuddy(self.choice)
        for name, key in options:
            self.choice.addItem(name, key)
        self.choice.setFixedWidth(196)
        self.choice.currentIndexChanged.connect(self.changed)
        layout.addWidget(self.choice)

    def describe(self, hint: str) -> None:
        self.hint.setText(hint)
        self.choice.setAccessibleDescription(hint)

    def select(self, value: str) -> None:
        with QSignalBlocker(self.choice):
            self.choice.setCurrentIndex(self.choice.findData(value))


class MemorySettings(QWidget):
    changed = Signal()
    privacy_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._active = ""
        self._desktop_on = True
        self._owners: dict[str, bool] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(20)
        personal = SettingsSection(
            "Personal memory",
            "Desktop conversations and your verified WhatsApp chat keep separate histories.",
        )
        self.desktop = _Option(
            "Chat and Live",
            [("Follow Privacy settings", "inherit"), ("Until app closes", "session")],
        )
        personal.add_widget(self.desktop)
        session = ("Current session", "session")
        off = ("No history", "off")
        self.owner = _Option(
            "WhatsApp · Verified owner", [("Follow private chat", "inherit"), session, off]
        )
        personal.add_widget(self.owner)
        layout.addWidget(personal)
        self.shared = SettingsSection(
            "Guests and groups",
            "Each guest and group has its own temporary history. "
            "They cannot access your personal conversations.",
        )
        self.guests = _Option("WhatsApp · Guests", [session, off])
        self.groups = _Option(
            "WhatsApp · Groups",
            [("Follow each group", "inherit"), ("AI exchanges only", "replies"), off],
        )
        self.shared.add_widget(self.guests)
        self.shared.add_widget(self.groups)
        layout.addWidget(self.shared)
        self.note = label(
            "No history starts each message or call fresh. A call keeps its own context "
            "until hangup. These settings leave existing saved history in place.",
            "settingsHint",
        )
        layout.addWidget(self.note)
        links = QHBoxLayout()
        privacy = navigation_link("Privacy & memory →")
        privacy.clicked.connect(self.privacy_requested)
        links.addWidget(privacy)
        links.addStretch()
        layout.addLayout(links)
        for option in (self.desktop, self.owner, self.guests, self.groups):
            option.changed.connect(self._changed)

    def refresh(self, settings: dict) -> None:
        self._desktop_on = memory_active(settings)
        self._owners.clear()
        for slot in Slot:
            owner = OwnerChat.read(
                settings.get(slot.key(OWNER_CHAT)), Access.read(slot.raw(settings))
            )
            if owner and owner.agent_id:
                self._owners[owner.agent_id] = owner.remember
        self._describe()

    def show_profile(self, profile: AgentProfile) -> None:
        self._active = profile.id
        custom = profile.id != CONVERSATION
        self.desktop.choice.setEnabled(custom)
        self.owner.setVisible(custom)
        self.shared.setVisible(custom)
        self.note.setVisible(custom)
        for key, value in profile.memory.model_dump().items():
            getattr(self, key).select(value)
        self._describe()

    def values(self) -> AgentMemory:
        return AgentMemory(
            desktop=self.desktop.choice.currentData(),
            owner=self.owner.choice.currentData(),
            guests=self.guests.choice.currentData(),
            groups=self.groups.choice.currentData(),
        )

    def _changed(self) -> None:
        self._describe()
        self.changed.emit()

    def _describe(self) -> None:
        memory = self.values()
        if memory.desktop == "session":
            self.desktop.describe("New messages stay in this app session. History search is off.")
        elif self._desktop_on:
            self.desktop.describe(
                "Saved locally. History search needs permission and stays within this profile."
            )
        else:
            self.desktop.describe(
                "Saving is off in Privacy & memory. New messages stay in this app session."
            )
        if memory.owner != "inherit":
            self.owner.describe(
                "Up to 12 exchanges while connected. Saved history is paused."
                if memory.owner == "session"
                else "No earlier messages, photos or calls are reused. Saved history is paused."
            )
        elif self._active not in self._owners:
            self.owner.describe("No verified owner chat uses this profile yet.")
        elif self._owners[self._active]:
            self.owner.describe(
                "Remember private chat is on. Up to 12 exchanges are encrypted on this device."
            )
        else:
            self.owner.describe(
                "Remember private chat is off. Up to 12 exchanges while connected."
            )
        self.guests.describe(
            "Up to 6 exchanges per guest, including their calls, until the listener stops."
            if memory.guests == "session"
            else "Each guest message or call starts without previous exchanges."
        )
        self.groups.describe(
            {
                "inherit": "Up to 12 AI chat messages, or 20 messages with Group context on.",
                "replies": "Only the last 12 messages exchanged with the assistant.",
                "off": "Only the message addressed to the assistant is included.",
            }[memory.groups]
        )
