"""Edit one event trigger and its delivery settings."""

from __future__ import annotations

from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import desktop_events, network_events, scheduled_events
from roomkit_assistant.automations import DEVICE, DOWNLOAD, FOLDER, TIMER, TRIGGERS, Rule
from roomkit_assistant.event_sources import DESTINATION_MODES
from roomkit_assistant.settings import load_setting
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.settings.event_delivery import Delivery, DeliverySource
from roomkit_assistant.widgets.settings.schedules import ReminderTiming


def rule_label(text: str, name: str = "hint") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


def rule_button(text: str, name: str = "") -> KeyboardButton:
    button = KeyboardButton(text)
    button.setCursor(Qt.PointingHandCursor)
    button.setObjectName(name)
    return button


def trigger_available(trigger: str) -> bool:
    if trigger == DEVICE:
        return network_events.available()
    if trigger == TIMER:
        return scheduled_events.available()
    return True


def _delivery_source(trigger: str) -> DeliverySource:
    if trigger == DEVICE:
        return "device"
    if trigger == TIMER:
        return "reminder"
    return "file"


class RuleForm(QWidget):
    def __init__(self, existing: Rule | None, triggers: list[str], rooms: dict[str, str]) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(rule_label("When", "step"))
        self.existing = existing
        rule = existing or Rule(triggers[0])
        self.when = QComboBox()
        self.when.setAccessibleName("When")
        for trigger in triggers:
            self.when.addItem(TRIGGERS[trigger], trigger)
        if existing and isinstance(model := self.when.model(), QStandardItemModel):
            for trigger, title in TRIGGERS.items():
                if trigger not in triggers and trigger_available(trigger):
                    self.when.addItem(f"{title} (already in use)", trigger)
                    model.item(self.when.count() - 1).setEnabled(False)
        self.when.setCurrentIndex(self.when.findData(rule.trigger))
        self.when.setEnabled(self.when.count() > 1)
        layout.addWidget(self.when)

        self.paths = {FOLDER: "", DOWNLOAD: ""}
        self.paths[rule.trigger] = rule.folder
        self.folder = rule_button("Choose folder…", "secondary")
        self.folder.clicked.connect(self._choose)
        self.path = rule_label("")
        self.pdf = QCheckBox("PDFs only")
        self.pdf.setChecked(rule.pdf_only)
        self.network = rule_label("Trusted networks only. Existing devices are skipped.")
        self.include_returns = QCheckBox("Include returning devices")
        self.include_returns.setChecked(rule.include_returns)
        self.include_returns.setToolTip(
            "RoomKit must detect a departure first. A quick restart can go unnoticed. "
            "Adjust the delay in Settings → Integrations → Event sources → Local network."
        )
        for field in (self.folder, self.path, self.pdf, self.network, self.include_returns):
            layout.addWidget(field)
        self.timing = None
        if TIMER in triggers:
            self.timing = ReminderTiming(rule.reminder or {"id": uuid4().hex})
            layout.addWidget(self.timing)
        layout.addSpacing(4)
        layout.addWidget(rule_label("Then", "step"))
        self.delivery = Delivery(
            {
                "rule_mode": rule.mode,
                "rule_room": rule.room,
                "rule_instruction": rule.instruction,
                "rule_read_file": rule.read_file,
                "rule_share_model": rule.share_model,
                "rule_share_services": rule.share_services,
                "conversation_memory": load_setting("conversation_memory"),
            },
            "rule",
            list(rooms.items()),
            source=_delivery_source(rule.trigger),
            compact=True,
        )
        layout.addWidget(self.delivery)
        self.delivery.mode.currentIndexChanged.connect(self._live_hint)
        self.when.currentIndexChanged.connect(self._trigger_changed)
        self._trigger_changed()
        # File access is a choice for this trigger only.
        self.when.currentIndexChanged.connect(lambda: self.delivery.read_file.setChecked(False))
        layout.addStretch()

    def _choose(self) -> None:
        trigger = self.when.currentData()
        path = QFileDialog.getExistingDirectory(self, "Choose a folder", self.paths[trigger])
        if path:
            self.paths[trigger] = path
            self._trigger_changed()

    def _trigger_changed(self) -> None:
        trigger = self.when.currentData()
        folder = trigger in (FOLDER, DOWNLOAD)
        self.delivery.set_source(_delivery_source(trigger))
        self.folder.setVisible(folder)
        self.path.setVisible(folder)
        self.pdf.setVisible(trigger == DOWNLOAD)
        self.network.setVisible(trigger == DEVICE)
        self.include_returns.setVisible(trigger == DEVICE)
        if self.timing is not None:
            self.timing.setVisible(trigger == TIMER)
        if folder:
            default = desktop_events.default_downloads() if trigger == DOWNLOAD else None
            self.path.setText(self.paths[trigger] or str(default or "Choose a folder to watch."))
        self._live_hint()

    def _live_hint(self) -> None:
        if self.delivery.mode.currentData() == "live":
            self.delivery.hint.setText(
                "In a personal Live session, the assistant can receive the full download "
                "path and speak."
                if self.when.currentData() == DOWNLOAD
                else "In a personal Live session, the assistant can read small text files "
                "from this folder and speak."
            )

    def result(self) -> Rule:
        trigger = self.when.currentData()
        mode = self.delivery.mode.currentData()
        if not mode or self.delivery.warning.text():
            raise ValueError(self.delivery.warning.text() or "Choose an action.")
        values = self.delivery.get_settings()
        room = values["rule_room"] if mode in DESTINATION_MODES else ""
        instruction = values["rule_instruction"]
        if trigger == TIMER and self.timing is not None:
            when = self.timing.when()
            if not scheduled_events.upcoming(when):
                raise ValueError(self.timing.preview.text())
            return Rule(
                TIMER,
                mode,
                room,
                reminder={
                    "id": self.timing.key,
                    "when": when,
                    "label": self.timing.name.text().strip(),
                    "mode": mode,
                    "room": room,
                    **({"instruction": instruction} if mode == "task" else {}),
                },
                instruction=instruction,
            )
        if trigger == FOLDER and not self.paths[FOLDER]:
            raise ValueError("Choose the folder to watch.")
        if trigger == DOWNLOAD and not (
            self.paths[DOWNLOAD] or desktop_events.default_downloads()
        ):
            raise ValueError("Choose your downloads folder.")
        return Rule(
            trigger,
            mode,
            room,
            self.paths.get(trigger, ""),
            trigger == DOWNLOAD and self.pdf.isChecked(),
            instruction=instruction,
            read_file=values.get("rule_read_file", False),
            include_returns=trigger == DEVICE and self.include_returns.isChecked(),
            share_model=values.get("rule_share_model", False),
            share_services=values.get("rule_share_services", False),
        )
