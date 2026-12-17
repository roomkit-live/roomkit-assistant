"""Choose an outgoing agent without editing the shared library or granting call access."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from roomkit_assistant.agent_profiles import (
    CONVERSATION,
    LIBRARY_ERROR,
    AgentLibrary,
    AgentProfile,
)
from roomkit_assistant.settings import PHONE_INSTRUCTION_LIMIT
from roomkit_assistant.widgets.settings.controls import FeedbackLabel, label, navigation_link


class PhoneProfiles(QWidget):
    selected = Signal(str)

    def __init__(self, settings: dict) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(8)
        heading = QHBoxLayout()
        title = label("Outgoing call agent", "settingsRowTitle")
        self.manage = navigation_link("Manage profiles →")
        heading.addWidget(title, 1)
        heading.addWidget(self.manage)
        layout.addLayout(heading)
        self.choice = QComboBox()
        self.choice.setObjectName("phone_profile_id")
        self.choice.setAccessibleName("Default agent for outgoing calls")
        self.choice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        title.setBuddy(self.choice)
        layout.addWidget(self.choice)
        self.summary = label("", "settingsHint")
        self.summary.setTextFormat(Qt.PlainText)
        layout.addWidget(self.summary)
        self.warning = FeedbackLabel()
        layout.addWidget(self.warning)
        self.choice.currentIndexChanged.connect(self._select)
        selected = settings.get("phone_profile_id", CONVERSATION)
        self.current = selected if isinstance(selected, str) else ""
        try:
            library = AgentLibrary.read(settings.get("agent_profiles", ""))
        except ValueError:
            self.choice.setEnabled(False)
            self.warning.set_status(LIBRARY_ERROR, "error")
            return
        self.set_profiles(library.by_id())

    def set_profiles(self, profiles: dict[str, AgentProfile]) -> None:
        self._profiles = profiles
        with QSignalBlocker(self.choice):
            self.choice.clear()
            for profile in profiles.values():
                self.choice.addItem(profile.name, profile.id)
            self.choice.setPlaceholderText("Choose an agent…")
            self.choice.setCurrentIndex(self.choice.findData(self.current))
        self._summary()

    def _select(self) -> None:
        if key := self.choice.currentData():
            self.current = key
            self._summary()
            self.selected.emit(key)

    def _summary(self) -> None:
        profile = self._profiles.get(self.current)
        if not profile:
            self.summary.clear()
            self.warning.set_status("Select an available agent to place calls.", "error")
            return
        self.summary.setText(
            f"{profile.voice_summary}. You can switch agents when approving a call."
        )
        self.warning.set_status(
            "Shorten this agent’s call instructions in Agent profiles before calling."
            if len(profile.call_instructions.strip()) > PHONE_INSTRUCTION_LIMIT
            else "",
            "error",
        )

    def get_settings(self) -> dict:
        return {"phone_profile_id": self.current} if self.choice.currentData() else {}
