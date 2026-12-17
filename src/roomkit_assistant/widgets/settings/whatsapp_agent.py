"""Keep a WhatsApp assignment stable while the profile library is edited."""

from __future__ import annotations

from typing import Literal

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from roomkit_assistant.agent_profiles import CONVERSATION, AgentProfile
from roomkit_assistant.task_model import provider_model_label
from roomkit_assistant.widgets.settings.controls import label, navigation_link

Scope = Literal["owner", "guests", "guest", "group"]


class WhatsAppAgentPicker(QWidget):
    changed = Signal()

    def __init__(self, scope: Scope, key: str | None = "") -> None:
        super().__init__()
        self.scope = scope
        self._profiles: dict[str, AgentProfile] = {}
        self._default = ""
        self._key = key
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 14, 20, 14)
        layout.setSpacing(9)
        title = "Default guest agent" if scope == "guests" else "Agent profile"
        layout.addWidget(label(title, "settingsRowTitle"))
        row = QHBoxLayout()
        self.choice = QComboBox()
        self.choice.setAccessibleName(title)
        self.choice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.choice.setProperty("settingsFormField", True)
        self.manage = navigation_link("Manage profiles →")
        row.addWidget(self.choice, 1)
        row.addWidget(self.manage)
        layout.addLayout(row)
        self.summary = label("", "settingsHint")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.summary)
        self.choice.currentIndexChanged.connect(self._choose)
        self.select(key)

    @property
    def key(self) -> str | None:
        return self._key

    @property
    def effective(self) -> str:
        return self._key if self._key is not None else self._default

    def _choose(self) -> None:
        self.select(self.choice.currentData())
        self.changed.emit()

    def set_profiles(self, profiles: dict[str, AgentProfile]) -> None:
        self._profiles = {k: p for k, p in profiles.items() if k != CONVERSATION}
        self.select(self._key)

    def set_default(self, key: str) -> None:
        self._default = key
        self.select(self._key)

    def select(self, key: str | None) -> None:
        self._key = key
        with QSignalBlocker(self.choice):
            self.choice.clear()
            if self.scope == "guest":
                default = self._profiles.get(self._default)
                title = (
                    default.name
                    if default
                    else "Missing agent"
                    if self._default
                    else "WhatsApp settings"
                )
                self.choice.addItem(f"Guest default · {title}", None)
            self.choice.addItem("Use WhatsApp settings", "")
            for agent in self._profiles.values():
                self.choice.addItem(agent.name, agent.id)
            if key and key not in self._profiles:
                self.choice.addItem("Missing agent", key)
            self.choice.setCurrentIndex(0 if key is None else self.choice.findData(key))
        hint = self._hint()
        selected = self._profiles.get(self.effective)
        if selected and selected.text_provider:
            model = provider_model_label(selected.text_provider, selected.text_model)
            hint = f"Text replies · {model}\n{hint}"
        if selected:
            memory = selected.memory
            mode = {"owner": memory.owner, "group": memory.groups}.get(self.scope, memory.guests)
            if mode == "off":
                hint += " This profile starts each message or call without history."
            elif mode == "replies":
                hint += " This profile excludes other group discussion."
            if self.scope == "owner" and mode != "inherit":
                hint += " This profile pauses Remember private chat."
        self.summary.setText(hint)

    def _hint(self) -> str:
        if not self.effective:
            if self.scope == "group":
                return "Only this group’s name and instructions apply."
            return "Keep the name and permissions configured here."
        agent = self._profiles.get(self.effective)
        if not agent:
            return "Replies paused. Choose an available profile or use WhatsApp settings."
        if self.scope == "group":
            return (
                "Uses the profile’s shared WhatsApp instructions and standard personality. "
                "The group keeps its name, trigger and instructions. No tools."
            )
        name = agent.display_name.strip() or agent.name
        context = (
            "Private instructions. Switching agents clears saved chat memory."
            if self.scope == "owner"
            else "Shared WhatsApp instructions only."
        )
        tools = []
        if "web_search" in agent.tools:
            tools.append("web search")
        if agent.whatsapp_call_text:
            tools.append("texts during calls")
        limits = (
            "Allows " + " and ".join(tools) + " when also enabled here."
            if tools
            else "Web search and texts during calls are off for this profile."
        )
        return f"Replies as {name}. {context} {limits}"
