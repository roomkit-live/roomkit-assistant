"""Shared choices for delivering a local observation."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QPlainTextEdit, QVBoxLayout, QWidget

from roomkit_assistant.event_sources import DESTINATION_MODES, MODES, NEW_ROOM
from roomkit_assistant.widgets.settings.controls import FeedbackLabel, SettingRow, label

_HINT = {
    "live": "Share with the assistant only during a personal Live conversation.",
    "activity": "Review in Activity until you quit the app. No desktop notification.",
    "notify": "Show a desktop notification and keep the event in Activity.",
    "save": "Keep in Activity and add a note to the conversation without calling the assistant.",
    "save_notify": "Keep in Activity, save a note and show a desktop notification.",
    "task": "Each event sends its summary and recent conversation messages to the model.",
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
        self.file_source = not background_only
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
        if self.mode.currentData() == "task":
            self.room.addItem("New conversation", NEW_ROOM)
        for room, title in rooms:
            self.room.addItem(title, room)
            self.room.setItemData(self.room.count() - 1, title, Qt.ToolTipRole)
        saved = settings.get(key + "_room") or ""
        if saved == NEW_ROOM and self.mode.currentData() != "task":
            saved = ""
        self._missing = saved if self.room.findData(saved) < 0 else ""
        if self._missing:
            self.room.addItem("Unavailable conversation", saved)
        self.room.setCurrentIndex(self.room.findData(saved))
        self.hint = label("", "settingsHint")
        self.warning = FeedbackLabel()
        self.target = SettingRow(
            "Conversation", "" if compact else "Saved on this computer", self.room
        )
        if compact and (row := self.target.layout()):
            row.setContentsMargins(0, 2, 0, 2)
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
        self.task = QWidget()
        self.task.setObjectName("taskOptions")
        fields = QVBoxLayout(self.task)
        fields.setContentsMargins(*((0, 0, 0, 0) if compact else (20, 0, 20, 12)))
        fields.setSpacing(8)
        fields.addWidget(label("Task instructions", "step"))
        self.instruction = QPlainTextEdit()
        self.instruction.setAccessibleName("Task instructions")
        self.instruction.setPlaceholderText("What should the assistant do each time?")
        self.instruction.setFixedHeight(72 if compact else 86)
        self.instruction.setPlainText(settings.get(key + "_instruction", ""))
        fields.addWidget(self.instruction)
        self.read_file = QCheckBox("Allow reading the arriving file")
        self.read_file.setChecked(settings.get(key + "_read_file") is True)
        fields.addWidget(self.read_file)
        self.access = label(
            "The model can read this file only if its folder and reader are enabled in Tools.",
            "settingsHint",
        )
        fields.addWidget(self.access)
        layout.addWidget(self.task)
        self.warning.setContentsMargins(20, 0, 20, 16)
        layout.addWidget(self.warning)
        self.mode.currentIndexChanged.connect(self._update)
        self.room.currentIndexChanged.connect(self._update)
        self.instruction.textChanged.connect(self._update)
        self.read_file.toggled.connect(self._update)
        self._update()

    def set_file_source(self, enabled: bool) -> None:
        self.file_source = enabled
        self._update()

    def set_memory(self, enabled: bool) -> None:
        self._memory = enabled
        self._update()

    def _update(self) -> None:
        mode = self.mode.currentData()
        task = mode == "task"
        new_index = self.room.findData(NEW_ROOM)
        with QSignalBlocker(self.room):
            if task and new_index < 0:
                self.room.insertItem(1, "New conversation", NEW_ROOM)
                if not self.room.currentData():
                    self.room.setCurrentIndex(1)
            elif not task and new_index >= 0:
                if self.room.currentIndex() == new_index:
                    self.room.setCurrentIndex(0)
                self.room.removeItem(new_index)
        hint = _HINT.get(mode, "Paused. Choose a delivery option.")
        if task and self.room.currentData() == NEW_ROOM:
            hint = "Each event sends its summary to the model and starts a new conversation."
        self.hint.setText(hint)
        self.target.setVisible(mode in DESTINATION_MODES)
        self.task.setVisible(task)
        self.read_file.setVisible(self.file_source)
        self.access.setVisible(self.file_source and self.read_file.isChecked())
        warning = ""
        if mode in DESTINATION_MODES:
            if not self._memory:
                warning = "Paused. Turn on Remember conversations in Privacy & memory."
            elif not self.room.currentData() or self.room.currentData() == self._missing:
                warning = "Paused. Choose a conversation."
            elif task and not self.instruction.toPlainText().strip():
                warning = "Enter instructions to run a task."
        self.warning.setText(warning)

    def get_settings(self) -> dict:
        task = self.mode.currentData() == "task"
        result = {
            self.key + "_mode": self.mode.currentData() or "",
            self.key + "_room": self.room.currentData() or "",
            self.key + "_instruction": self.instruction.toPlainText().strip() if task else "",
        }
        if self.file_source:
            result[self.key + "_read_file"] = task and self.read_file.isChecked()
        return result
