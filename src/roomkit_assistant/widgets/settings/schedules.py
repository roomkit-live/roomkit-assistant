"""Edit local reminders. Preview the exact native rule used on Settings close."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from functools import partial
from uuid import uuid4

from PySide6.QtCore import QDateTime, Qt, QTime, QTimeZone
from PySide6.QtWidgets import (
    QComboBox,
    QDateTimeEdit,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import scheduled_events as scheduled
from roomkit_assistant.widgets.settings.controls import (
    FeedbackLabel,
    SettingRow,
    SettingsSection,
)
from roomkit_assistant.widgets.settings.event_delivery import Delivery


class ReminderTiming(SettingsSection):
    def __init__(self, item: dict) -> None:
        super().__init__("Reminder")
        self.key = item["id"]
        self.name = QLineEdit(item.get("label", ""))
        self.name.setMaxLength(120)
        self.name.setPlaceholderText("Review downloads")
        self.name.setFixedWidth(215)
        self.add_row("Label", "Visible in notifications and saved notes.", self.name)
        self.kind = QComboBox()
        self.kind.addItem("Once", "once")
        self.kind.addItem("At intervals", "interval_seconds")
        self.kind.addItem("Cron", "cron")
        when = item.get("when", {})
        kind = next((k for k in ("once", "interval_seconds", "cron") if k in when), "once")
        self.kind.setCurrentIndex(self.kind.findData(kind))
        self.add_row("Schedule", "", self.kind)

        self.once = QDateTimeEdit()
        self.once.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.once.setCalendarPopup(True)
        if "once" in when:
            at = QDateTime.fromString(str(when["once"]), Qt.ISODate).toLocalTime()
        else:
            at = QDateTime.currentDateTime().addSecs(3600)
            at.setTime(QTime(at.time().hour(), at.time().minute()))
        self.once.setDateTime(at)
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 525600)
        self.minutes.setSuffix(" min")
        self.minutes.setValue(when.get("interval_seconds", 1800) // 60)
        self.anchor = when.get("anchor") or datetime.now(UTC).isoformat()
        self.cron = QLineEdit(str(when.get("cron", "0 8 * * 1-5")))
        self.zone = QLineEdit(
            str(when.get("timezone", bytes(QTimeZone.systemTimeZoneId().data()).decode()))
        )
        self.cron.setFixedWidth(215)
        self.zone.setFixedWidth(215)
        self.fields = [
            ("once", SettingRow("Date and time", "Local time on this computer.", self.once)),
            (
                "interval_seconds",
                SettingRow("Every", "Elapsed time between reminders.", self.minutes),
            ),
            ("cron", SettingRow("Cron", "Minute, hour, day, month, weekday.", self.cron)),
            ("cron", SettingRow("Time zone", "For example, America/Toronto.", self.zone)),
        ]
        for _, field in self.fields:
            self.content.addWidget(field)
        self.preview = FeedbackLabel()
        self.preview.setContentsMargins(20, 0, 20, 16)
        self.content.addWidget(self.preview)
        self.kind.currentIndexChanged.connect(self._refresh)
        self.once.dateTimeChanged.connect(self._refresh)
        self.minutes.valueChanged.connect(self._refresh)
        self.cron.textChanged.connect(self._refresh)
        self.zone.textChanged.connect(self._refresh)
        self._refresh()

    def when(self) -> dict:
        match self.kind.currentData():
            case "once":
                return {"once": self.once.dateTime().toUTC().toString(Qt.ISODate)}
            case "interval_seconds":
                return {"interval_seconds": self.minutes.value() * 60, "anchor": self.anchor}
            case _:
                return {"cron": self.cron.text().strip(), "timezone": self.zone.text().strip()}

    def _refresh(self) -> None:
        for kind, field in self.fields:
            field.setVisible(kind == self.kind.currentData())
        at = scheduled.upcoming(self.when())
        if at:
            self.preview.set_status(f"Next reminder · {at:%a, %b %d, %Y at %H:%M %Z}")
        elif self.kind.currentData() == "once":
            self.preview.set_status("No future reminder. Choose a later time.", "warning")
        else:
            self.preview.set_status("Paused. Check the expression and time zone.", "warning")


class ReminderEditor(ReminderTiming):
    def __init__(self, item: dict, rooms: list[tuple[str, str]], memory: bool) -> None:
        super().__init__(item)
        self.delivery = Delivery(
            {
                "conversation_memory": memory,
                "schedule_mode": item.get("mode", "notify"),
                "schedule_room": item.get("room", ""),
                "schedule_instruction": item.get("instruction", ""),
            },
            "schedule",
            rooms,
            source="reminder",
        )
        self.add_widget(self.delivery)
        self.remove = QPushButton("Remove")
        self.add_row("Remove reminder", "", self.remove)

    def definition(self) -> dict:
        delivery = self.delivery.get_settings()
        return {
            "id": self.key,
            "label": self.name.text().strip(),
            "when": self.when(),
            "mode": delivery["schedule_mode"],
            "room": delivery["schedule_room"],
            **(
                {"instruction": delivery["schedule_instruction"]}
                if delivery["schedule_mode"] == "task"
                else {}
            ),
        }


class Schedules(QWidget):
    def __init__(self, settings: dict, rooms: list[tuple[str, str]]) -> None:
        super().__init__()
        self._rooms = rooms
        self.task_model = ""
        self._memory = bool(settings.get("conversation_memory", True))
        self._raw = settings.get(scheduled.SETTING, "[]")
        self._available = scheduled.available()
        self.editors: list[ReminderEditor] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(18)
        self.add = QPushButton("Add reminder")
        self.add.setEnabled(self._available)
        self.add.clicked.connect(self._add)
        section = SettingsSection(
            "Scheduled reminders",
            "Reminders run while the app is open. They never start a voice conversation. "
            "Missed reminders are skipped when you reopen the app.",
        )
        if self._available:
            section.add_row("Once, interval or cron", "", self.add)
        else:
            section.add_row(
                "Unavailable", "Requires a version of roomkit-tools with scheduling.", self.add
            )
        layout.addWidget(section)
        self._list = QVBoxLayout()
        self._list.setSpacing(18)
        layout.addLayout(self._list)
        if self._available:
            for item in scheduled.definitions(self._raw):
                self._append(item)

    def _add(self) -> None:
        editor = self._append({"id": uuid4().hex})
        editor.name.setFocus()

    def _append(self, item: dict) -> ReminderEditor:
        editor = ReminderEditor(item, self._rooms, self._memory)
        if self.task_model:
            editor.delivery.set_task_model(self.task_model)
        self.editors.append(editor)
        self._list.addWidget(editor)
        editor.remove.clicked.connect(partial(self._remove, editor))
        return editor

    def _remove(self, editor: ReminderEditor) -> None:
        self.editors.remove(editor)
        self._list.removeWidget(editor)
        editor.deleteLater()

    def set_memory(self, enabled: bool) -> None:
        self._memory = enabled
        for editor in self.editors:
            editor.delivery.set_memory(enabled)

    def get_settings(self) -> dict:
        if not self._available:
            return {scheduled.SETTING: self._raw}
        return {scheduled.SETTING: json.dumps([item.definition() for item in self.editors])}
