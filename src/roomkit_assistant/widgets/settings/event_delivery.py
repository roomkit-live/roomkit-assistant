"""Shared choices for delivering a local observation."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QVBoxLayout, QWidget

from roomkit_assistant.event_sources import MODES, SAVE_MODES
from roomkit_assistant.widgets.settings.controls import FeedbackLabel, SettingRow, label

_HINT = {
    "live": "Share with the assistant only during a personal Live conversation.",
    "activity": "Review in Activity until you quit the app. No desktop notification.",
    "notify": "Show a desktop notification and keep the event in Activity.",
    "save": "Keep in Activity and add a note to the conversation without calling the assistant.",
    "save_notify": "Keep in Activity, save a note and show a desktop notification.",
}


class Delivery(QWidget):
    """Room IDs survive renames. Never silently substitute another conversation."""

    def __init__(
        self,
        settings: dict,
        key: str,
        rooms: list[tuple[str, str]],
        *,
        background_only: bool = False,
        compact: bool = False,
    ) -> None:
        super().__init__()
        self.key = key
        self._memory = bool(settings.get("conversation_memory", True))
        self.mode = QComboBox()
        self.mode.setObjectName(key + "_mode")
        for mode, title in MODES.items():
            if mode == "live" and background_only:
                continue
            self.mode.addItem(title, mode)
        self.mode.setCurrentIndex(
            self.mode.findData(
                settings.get(key + "_mode", "notify" if background_only else "live")
            )
        )
        self.room = QComboBox()
        self.room.setObjectName(key + "_room")
        self.room.setFixedWidth(215)
        self.room.addItem("Choose a conversation…", "")
        for room, title in rooms:
            self.room.addItem(title, room)
            self.room.setItemData(self.room.count() - 1, title, Qt.ToolTipRole)
        saved = settings.get(key + "_room") or ""
        self._missing = saved if self.room.findData(saved) < 0 else ""
        if self._missing:
            self.room.addItem("Unavailable conversation", saved)
        self.room.setCurrentIndex(self.room.findData(saved))
        self.hint = label("", "settingsHint")
        self.warning = FeedbackLabel()
        self.target = SettingRow("Conversation", "Saved on this computer", self.room)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10 if compact else 0)
        if compact:
            self.mode.setAccessibleName("Then")
            layout.addWidget(self.mode)
        else:
            layout.addWidget(SettingRow("Delivery", "", self.mode))
            self.hint.setContentsMargins(20, 0, 20, 16)
        layout.addWidget(self.hint)
        layout.addWidget(self.target)
        self.warning.setContentsMargins(20, 0, 20, 16)
        layout.addWidget(self.warning)
        self.mode.currentIndexChanged.connect(self._update)
        self.room.currentIndexChanged.connect(self._update)
        self._update()

    def set_memory(self, enabled: bool) -> None:
        self._memory = enabled
        self._update()

    def _update(self) -> None:
        mode = self.mode.currentData()
        self.hint.setText(_HINT.get(mode, "Paused. Choose a delivery option."))
        self.target.setVisible(mode in SAVE_MODES)
        warning = ""
        if mode in SAVE_MODES:
            if not self._memory:
                warning = "Paused. Turn on Remember conversations in Privacy & memory."
            elif not self.room.currentData() or self.room.currentData() == self._missing:
                warning = "Paused. Choose an existing saved conversation."
        self.warning.setText(warning)

    def get_settings(self) -> dict:
        return {
            self.key + "_mode": self.mode.currentData() or "",
            self.key + "_room": self.room.currentData() or "",
        }
