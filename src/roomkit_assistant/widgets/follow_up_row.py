"""One saved follow-up in Automations. A check refreshes the row in place."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from roomkit_assistant.alert_channels import AlertStore
from roomkit_assistant.follow_ups import stock
from roomkit_assistant.follow_ups.model import FollowUp
from roomkit_assistant.follow_ups.service import now
from roomkit_assistant.widgets.alert_options import AlertButton
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.settings.controls import FeedbackLabel, StatusBadge
from roomkit_assistant.widgets.thinking_indicator import ThinkingIndicator


def _label(name: str) -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(name)
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    return label


def _button(text: str, name: str = "watchAction") -> KeyboardButton:
    button = KeyboardButton(text)
    button.setObjectName(name)
    button.setCursor(Qt.PointingHandCursor)
    return button


def _stamp(when: datetime) -> str:
    return when.astimezone().strftime("%b %d, %H:%M")


class FollowUpRow(QFrame):
    change_requested = Signal(object, str, object)

    def __init__(
        self, item: FollowUp, store: AlertStore | None = None, *, agent: str = ""
    ) -> None:
        super().__init__()
        self.item = item
        self._agent = agent
        self.setObjectName("ruleCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 8)
        layout.setSpacing(5)

        header = QHBoxLayout()
        self.title = _label("ruleTitle")
        self.badge = StatusBadge()
        self.badge.setObjectName("watchState")
        header.addWidget(self.title, 1)
        header.addWidget(self.badge, 0, Qt.AlignTop)
        layout.addLayout(header)
        subtitle = QHBoxLayout()
        self.condition = _label("ruleAction")
        self.interval = _label("hint")
        self.interval.setWordWrap(False)
        subtitle.addWidget(self.condition, 1)
        subtitle.addWidget(self.interval)
        layout.addLayout(subtitle)

        layout.addSpacing(3)
        columns = QHBoxLayout()
        columns.setSpacing(12)
        self.last = _label("hint")
        self.reading = FeedbackLabel()
        self.reading.setObjectName("watchValue")
        self.next = _label("hint")
        self.schedule = _label("watchTime")
        self.checking = ThinkingIndicator("Checking", inset=0)
        for caption, value in ((self.last, self.reading), (self.next, self.schedule)):
            column = QVBoxLayout()
            column.setSpacing(3)
            column.addWidget(caption)
            column.addWidget(value)
            if value is self.schedule:
                column.addWidget(self.checking)
            columns.addLayout(column, 1)
        layout.addLayout(columns)
        layout.addSpacing(3)

        actions = QHBoxLayout()
        actions.setSpacing(4)
        self.check = _button("Check now", "checkNow")
        self.toggle = _button("Pause")
        self.more = _button("Details")
        self.more.setCheckable(True)
        actions.addWidget(self.check)
        actions.addWidget(self.toggle)
        actions.addStretch()
        actions.addWidget(self.more)
        layout.addLayout(actions)

        self.details = QWidget()
        extra = QVBoxLayout(self.details)
        extra.setContentsMargins(0, 4, 0, 0)
        extra.setSpacing(6)
        self.alerts = AlertButton(store, item.watch_id, item.proposal.title) if store else None
        if self.alerts:
            extra.addWidget(self.alerts)
        self.source = _label("hint")
        self.timing = _label("hint")
        self.recent = _label("watchTime")
        self.attempts = _label("hint")
        self.remove = _button("Remove", "removeWatch")
        for label in (self.source, self.timing, self.recent, self.attempts):
            extra.addWidget(label)
        extra.addWidget(self.remove, 0, Qt.AlignRight)
        layout.addWidget(self.details)
        self.details.hide()

        self.more.toggled.connect(self._expand)
        self.check.clicked.connect(
            lambda: self.change_requested.emit(self.item, "check_now", self.check)
        )
        self.toggle.clicked.connect(self._toggle)
        self.remove.clicked.connect(
            lambda: self.change_requested.emit(self.item, "remove", self.remove)
        )
        self.refresh(item)

    def _toggle(self) -> None:
        action = "pause" if self.item.state == "active" else "resume"
        self.change_requested.emit(self.item, action, self.toggle)

    def _expand(self, expanded: bool) -> None:
        self.details.setVisible(expanded)
        self.more.setText("Hide details" if expanded else "Details")
        self._reset_removal()

    def _reset_removal(self) -> None:
        self.remove.setProperty("confirm", False)
        self.remove.setText("Remove")
        self.remove.setAccessibleName(f"Remove {self.item.proposal.title}")

    def refresh(self, item: FollowUp) -> None:
        changed = self.item.proposal != item.proposal
        self.item = item
        rule = item.proposal
        self.title.setText(rule.title)
        expired = item.state != "matched" and now() >= item.expires
        state = "expired" if expired else item.state
        self.badge.set_status(
            state.capitalize(), "success" if state in ("active", "matched") else "neutral"
        )
        measure = "" if rule.backend == "web" else f"{rule.measurement} "
        if rule.backend == stock.BACKEND:
            measure = f"{rule.resource} "
        self.condition.setText(f"Alert  ·  {measure}{rule.target}")
        self.interval.setText(rule.interval)
        self.interval.setVisible(state in ("active", "paused"))
        if item.checked:
            checked = item.checked.astimezone()
            stamp = (
                checked.strftime("%H:%M")
                if checked.date() == datetime.now().date()
                else _stamp(checked)
            )
            self.last.setText(f"Checked  ·  {stamp}")
            self.last.setToolTip(_stamp(checked))
        else:
            self.last.setText("First check")
            self.last.setToolTip("")
        self.reading.set_status(
            item.reading if item.checked or item.problem else "Pending",
            "warning" if item.problem else "neutral",
        )
        checking = state == "active" and item.checking
        self.checking.setVisible(checking)
        self.schedule.setVisible(not checking)
        if state == "active" and item.due and item.due < item.expires:
            self.next.setText("Next check")
            self.schedule.setText(_stamp(item.due))
        elif state == "matched":
            self.next.setText("Checks stopped")
            self.schedule.setText("Condition met")
        else:
            self.next.setText("Ended" if state == "expired" else "Ends")
            self.schedule.setText(_stamp(item.expires))

        if self.alerts:
            self.alerts.setVisible(state in ("active", "paused"))
            if changed:
                self.alerts.title = rule.title
                self.alerts.refresh()
        self.check.setVisible(state == "active")
        self.check.setDisabled(item.checking)
        self.check.setAccessibleName(f"Check {rule.title} now")
        self.toggle.setVisible(state in ("active", "paused"))
        self.toggle.setText("Pause" if state == "active" else "Resume")
        self.toggle.setAccessibleName(f"{self.toggle.text()} {rule.title}")
        self.more.setAccessibleName(f"Details for {rule.title}")
        lines = [rule.measurement, rule.host, f"Agent  ·  {self._agent}" if self._agent else ""]
        self.source.setText("\n".join(filter(None, lines)))
        self.source.setToolTip(rule.resource)
        self.timing.setText(f"Started {_stamp(item.started)}  ·  Ends {_stamp(item.expires)}")
        self.timing.setVisible(state in ("active", "paused"))
        self.recent.setText(
            f"Recent checks ({len(item.history)})" if item.history else "No checks yet"
        )
        self.attempts.setText(
            "\n".join(a.label(rule.reading_unit) for a in reversed(item.history))
        )
        self.attempts.setVisible(bool(item.history))
        self._reset_removal()


def styles(c: dict[str, str]) -> str:
    return (
        "QLabel#watchState { font-size: 11px; font-weight: 600;"
        " padding: 3px 8px; border-radius: 9px; }"
        f"QLabel#watchState {{ color: {c['muted']}; background: {c['soft']}; }}"
        f"QLabel#watchState[tone=success] {{ color: {c['success']};"
        f" background: {c['success_bg']}; }}"
        "QLabel#watchValue { font-size: 17px; font-weight: 600; }"
        f"QLabel#watchValue[tone=warning] {{ color: {c['warning']}; font-size: 12px; }}"
        "QLabel#watchTime { font-size: 13px; font-weight: 600; }"
        "QPushButton#watchAction, QPushButton#checkNow, QPushButton#removeWatch {"
        " padding: 5px 8px; font-size: 12px; }"
        f"QPushButton#checkNow:enabled {{ color: {c['accent']}; background: {c['selected']}; }}"
        f"QPushButton#checkNow:hover:enabled {{ border-color: {c['accent']}; }}"
        f"QPushButton#removeWatch {{ color: {c['error']}; }}"
    )
