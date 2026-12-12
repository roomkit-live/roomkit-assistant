"""Shared choices for delivering a local observation."""

from __future__ import annotations

from typing import Literal

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QPlainTextEdit, QVBoxLayout, QWidget

from roomkit_assistant.event_sources import (
    ANNOUNCE_ROOM,
    DESTINATION_MODES,
    LIVE_ROOM,
    MODES,
    NEW_CONVERSATIONS,
    NEW_ROOM,
)
from roomkit_assistant.settings import load_setting
from roomkit_assistant.task_model import model_label
from roomkit_assistant.widgets.settings.controls import FeedbackLabel, SettingRow, label

type DeliverySource = Literal["file", "device", "reminder"]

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
        source: DeliverySource = "file",
        compact: bool = False,
    ) -> None:
        super().__init__()
        self.key = key
        self.source = source
        self._task_model = model_label(settings if "vc_llm_provider" in settings else None)
        self._memory = bool(settings.get("conversation_memory", True))
        self.mode = QComboBox()
        self.mode.setObjectName(key + "_mode")
        for mode, title in MODES.items():
            if mode == "live" and source != "file":
                continue
            self.mode.addItem(title, mode)
        self.mode.setCurrentIndex(
            self.mode.findData(
                settings.get(key + "_mode", "live" if source == "file" else "notify")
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
        self.format_choice = QComboBox()
        self.format_choice.setFixedWidth(215)
        for value, title in NEW_CONVERSATIONS.items():
            self.format_choice.addItem(title, value)
        if saved in NEW_CONVERSATIONS:
            self.format_choice.setCurrentIndex(self.format_choice.findData(saved))
            saved = NEW_ROOM if self.mode.currentData() == "task" else ""
        self._missing = saved if self.room.findData(saved) < 0 else ""
        if self._missing:
            self.room.addItem("Unavailable conversation", saved)
        self.room.setCurrentIndex(self.room.findData(saved))
        self.hint = label("", "settingsHint")
        self.hint.setTextFormat(Qt.PlainText)
        self.warning = FeedbackLabel()
        self.target = SettingRow(
            "Conversation", "" if compact else "Saved on this computer", self.room
        )
        self.format_row = SettingRow("Format", "", self.format_choice)
        if compact and (row := self.format_row.layout()):
            row.setContentsMargins(0, 2, 0, 2)
        if compact and (row := self.target.layout()):
            row.setContentsMargins(0, 2, 0, 2)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6 if compact else 0)
        if compact:
            self.mode.setAccessibleName("Then")
            layout.addWidget(self.mode)
        else:
            layout.addWidget(SettingRow("Delivery", "", self.mode))
            self.hint.setContentsMargins(20, 0, 20, 16)
        layout.addWidget(self.hint)
        layout.addWidget(self.target)
        layout.addWidget(self.format_row)
        self.voice_hint = label("", "settingsHint")
        if compact:
            hangup = (
                f"Auto-hangup · {load_setting('idle_hangup_seconds')} s"
                if load_setting("idle_hangup_enabled")
                else "Auto-hangup off"
            )
            quiet = (
                f"Quiet hours {load_setting('event_quiet_start')}–"
                f"{load_setting('event_quiet_end')}"
                if load_setting("event_quiet_enabled")
                else "Quiet hours off"
            )
            self.voice_hint.setText(f"{hangup}    ·    {quiet}")
            self.voice_hint.setToolTip("Settings → Wake Word")
        else:
            self.voice_hint.setContentsMargins(20, 0, 20, 16)
            self.voice_hint.setText("Set quiet hours and automatic hangup in Wake Word.")
        layout.addWidget(self.voice_hint)
        self.task = QWidget()
        self.task.setObjectName("taskOptions")
        fields = QVBoxLayout(self.task)
        fields.setContentsMargins(*((0, 0, 0, 0) if compact else (20, 0, 20, 12)))
        fields.setSpacing(4 if compact else 8)
        fields.addWidget(label("Task instructions", "step"))
        self.instruction = QPlainTextEdit()
        self.instruction.setAccessibleName("Task instructions")
        self.instruction.setPlaceholderText("What should the assistant do each time?")
        self.instruction.setFixedHeight(64 if compact else 86)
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
        self.share_model = QCheckBox("Share device make and model with AI")
        self.share_model.setChecked(settings.get(key + "_share_model") is True)
        fields.addWidget(self.share_model)
        self.share_services = QCheckBox("Share advertised services with AI")
        self.share_services.setChecked(settings.get(key + "_share_services") is True)
        fields.addWidget(self.share_services)
        self.device_hint = label("", "settingsHint")
        fields.addWidget(self.device_hint)
        layout.addWidget(self.task)
        self.warning.setContentsMargins(20, 0, 20, 16)
        layout.addWidget(self.warning)
        self.mode.currentIndexChanged.connect(self._update)
        self.room.currentIndexChanged.connect(self._update)
        self.format_choice.currentIndexChanged.connect(self._update)
        self.instruction.textChanged.connect(self._update)
        self.read_file.toggled.connect(self._update)
        self.share_model.toggled.connect(self._update)
        self.share_services.toggled.connect(self._update)
        self._update()

    def set_source(self, source: DeliverySource) -> None:
        self.source = source
        live = self.mode.findData("live")
        if source != "file" and live >= 0:
            if self.mode.currentData() == "live":
                self.mode.setCurrentIndex(self.mode.findData("activity"))
            self.mode.removeItem(live)
        elif source == "file" and live < 0:
            self.mode.addItem(MODES["live"], "live")
        self._update()

    def set_memory(self, enabled: bool) -> None:
        self._memory = enabled
        self._update()

    def set_task_model(self, model: str) -> None:
        self._task_model = model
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
        new = task and self.room.currentData() == NEW_ROOM
        self.format_row.setVisible(new)
        kind = self.format_choice.currentData() if new else None
        self.voice_hint.setVisible(kind in (LIVE_ROOM, ANNOUNCE_ROOM))
        if kind == LIVE_ROOM:
            hint = (
                "Live opens the microphone and speaks first. It uses your Live model "
                f"and tools. If busy or in quiet hours, the task runs on {self._task_model}."
            )
        elif kind == ANNOUNCE_ROOM:
            hint = (
                f"Task model · {self._task_model}\nLive opens the microphone to announce "
                "the result. Quiet hours keep it written."
            )
        elif task:
            if new:
                hint = "Each event starts a new conversation in writing."
            hint = f"Task model · {self._task_model}\n{hint}"
        self.hint.setToolTip(
            "Settings → Conversation → Tasks" if task and kind != LIVE_ROOM else ""
        )
        self.hint.setText(hint)
        self.target.setVisible(mode in DESTINATION_MODES)
        self.task.setVisible(task)
        allow_read = self.source == "file" and kind != LIVE_ROOM
        self.read_file.setVisible(allow_read)
        self.access.setVisible(allow_read and self.read_file.isChecked())
        self.share_model.setVisible(self.source == "device")
        self.share_services.setVisible(self.source == "device")
        self.device_hint.setVisible(self.source == "device")
        if self.share_model.isChecked() and self.share_services.isChecked():
            hint = "With no details, the task still runs on the alert alone."
        elif self.share_model.isChecked():
            hint = "Some devices only announce services. Include them for more clues."
        elif self.share_services.isChecked():
            hint = "Services such as Google Cast can suggest what a device does."
        else:
            hint = "The task gets only the alert. Share details to help identify it."
        self.device_hint.setText(hint)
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
        room = self.room.currentData() or ""
        if task and room == NEW_ROOM:
            room = self.format_choice.currentData()
        result = {
            self.key + "_mode": self.mode.currentData() or "",
            self.key + "_room": room,
            self.key + "_instruction": self.instruction.toPlainText().strip() if task else "",
        }
        if self.source == "file":
            result[self.key + "_read_file"] = (
                task and room != LIVE_ROOM and self.read_file.isChecked()
            )
        elif self.source == "device":
            result[self.key + "_share_model"] = task and self.share_model.isChecked()
            result[self.key + "_share_services"] = task and self.share_services.isChecked()
        return result
