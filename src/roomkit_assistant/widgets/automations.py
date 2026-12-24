"""Compact When / Then editor over the same source rules as Integrations."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from functools import partial

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant import network_events, scheduled_events
from roomkit_assistant.agent_profiles import AgentLibrary
from roomkit_assistant.alert_channels import AlertStore
from roomkit_assistant.automations import TIMER, TRIGGERS, Rule, rules
from roomkit_assistant.follow_ups.model import FollowUp
from roomkit_assistant.follow_ups.service import FollowUps
from roomkit_assistant.settings import load_setting
from roomkit_assistant.skill_tasks.model import TaskReview
from roomkit_assistant.skill_tasks.service import SkillTasks, local_change
from roomkit_assistant.theme_live import bind_theme
from roomkit_assistant.widgets import follow_up_row
from roomkit_assistant.widgets.automation_rule_form import RuleForm as RuleForm
from roomkit_assistant.widgets.automation_rule_form import rule_button as _button
from roomkit_assistant.widgets.automation_rule_form import rule_label as _label
from roomkit_assistant.widgets.automation_rule_form import trigger_available
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.settings.controls import FeedbackLabel
from roomkit_assistant.widgets.skill_task_row import SkillTaskRow
from roomkit_assistant.widgets.sliding_panel import SlidingPanel

_NO_AGENT = "Unavailable profile"


def _agent_names() -> dict[str, str]:
    try:
        library = AgentLibrary.read(load_setting("agent_profiles"))
    except ValueError:
        library = AgentLibrary()
    return {key: profile.name for key, profile in library.by_id().items()}


def _confirmed(button: KeyboardButton) -> bool:
    if button.property("confirm"):
        return True
    button.setProperty("confirm", True)
    button.setText("Confirm removal")
    button.setAccessibleName("Confirm removal")
    return False


class Automations(SlidingPanel):
    saved = Signal()

    def __init__(
        self,
        parent: QWidget,
        rooms: Callable[[], dict[str, str]],
        follow_ups: FollowUps | None = None,
        skill_tasks: SkillTasks | None = None,
    ) -> None:
        super().__init__("Automations", parent, from_right=True)
        self._rooms = rooms
        self._follow_ups = follow_ups
        self._skill_tasks = skill_tasks
        self._skill_rows: dict[str, SkillTaskRow] = {}
        if skill_tasks is not None:
            skill_tasks.changed.connect(self._refresh_skill_tasks)
        self._watch_rows: dict[str, follow_up_row.FollowUpRow] = {}
        if follow_ups is not None:
            follow_ups.changed.connect(self._refresh_follow_ups)
        self._destinations: dict[str, str] = {}
        self.form: RuleForm | None = None
        self._edit_buttons: dict[str, KeyboardButton] = {}
        self._overview_offset = 0
        self._direct_edit = False
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self.body.addWidget(self._scroll, 1)
        self.warning = FeedbackLabel()
        self.warning.setContentsMargins(10, 8, 10, 8)
        self.body.addWidget(self.warning)
        footer = QHBoxLayout()
        footer.setContentsMargins(8, 12, 8, 0)
        footer.setSpacing(10)
        self.cancel = _button("Cancel", "cancelAction")
        self.cancel.clicked.connect(self.go_back)
        self.save = _button("Save automation", "primaryAction")
        self.save.clicked.connect(self._save)
        self.add_rule = _button("New automation", "primaryAction")
        self.add_rule.clicked.connect(lambda: self._edit(None))
        footer.addWidget(self.cancel, 1)
        footer.addWidget(self.save, 1)
        footer.addWidget(self.add_rule, 1)
        self.body.addLayout(footer)
        self._triggers: list[str] = []
        bind_theme(self, self._render_theme)

    def open_rules(
        self,
        channel: str = "",
        *,
        new: bool = False,
        origin: QWidget | None = None,
        watch_id: str = "",
    ) -> None:
        self._overview()
        self.present(origin)
        if channel == "skill_task":
            if saved := self._skill_rows.get(watch_id):
                saved.more.setChecked(True)
                saved.more.setFocus()
                self._scroll.verticalScrollBar().setValue(saved.y() - 8)
            else:
                self.warning.setText("This scheduled skill is no longer available.")
        elif channel == "follow_up":
            if row := self._watch_rows.get(watch_id):
                row.more.setChecked(True)
                row.more.setFocus()
                self._scroll.verticalScrollBar().setValue(row.y() - 8)
            else:
                self.warning.setText("This follow-up is no longer available.")
        elif channel:
            rule = next((rule for rule in rules() if rule.channel == channel), None)
            if rule and trigger_available(rule.trigger):
                self._edit(rule, direct=origin is not None)
            else:
                self.warning.setText("This automation is no longer available.")
        elif new and self._triggers:
            self._edit(None, direct=origin is not None)

    def go_back(self) -> None:
        if self.form is not None:
            existing = self.form.existing
            self._overview()
            # An event opens its rule directly, skipping the automation list.
            if not self._direct_edit:
                button = self._edit_buttons.get(existing.channel) if existing else self.add_rule
                if button is not None and button.isVisible() and button.isEnabled():
                    button.setFocus()
                else:
                    self._close.setFocus()
                self._scroll.verticalScrollBar().setValue(self._overview_offset)
                return
        super().go_back()

    def _page(self, page: QWidget, editing: bool) -> None:
        self.warning.setText("")
        if previous := self._scroll.takeWidget():
            previous.hide()
            previous.deleteLater()
        self._scroll.setWidget(page)
        self._scroll.verticalScrollBar().setValue(0)
        self.cancel.setVisible(editing)
        self.save.setVisible(editing)
        self.add_rule.setVisible(not editing and bool(self._triggers))

    def _overview(self) -> None:
        self.form = None
        self._edit_buttons.clear()
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 4, 8, 0)
        layout.setSpacing(12)
        try:
            self._destinations = self._rooms()
        except sqlite3.Error:
            self._destinations = {}
            layout.addWidget(_label("Saved conversations are unavailable."))
        entries = rules()
        taken = {rule.trigger for rule in entries if rule.trigger != TIMER}
        self._triggers = [t for t in TRIGGERS if trigger_available(t) and t not in taken]
        agents = _agent_names()
        self._skill_rows.clear()
        if self._skill_tasks:
            try:
                tasks = self._skill_tasks.store.schedules()
                if tasks:
                    layout.addWidget(_label(f"Scheduled skills ({len(tasks)})", "ruleTitle"))
                    layout.addWidget(
                        _label("Keep the app open for daily briefings and new matches.")
                    )
                for owner, task in tasks:
                    key = task["automation_id"]
                    store = self._skill_tasks.store
                    search = SkillTaskRow(
                        task,
                        store.messages(key),
                        store.sources(key),
                        store,
                        agent=agents.get(owner, _NO_AGENT),
                    )
                    search.change_requested.connect(self._change_skill_task)
                    self._skill_rows[key] = search
                    layout.addWidget(search)
            except (OSError, sqlite3.Error, ValueError, KeyError):
                layout.addWidget(_label("Scheduled skills unavailable."))
        self._watch_rows.clear()
        try:
            watches = self._follow_ups.store.entries() if self._follow_ups else []
        except (OSError, sqlite3.Error, ValueError):
            watches = []
            layout.addWidget(_label("Saved follow-ups are unavailable."))
        if watches:
            layout.addWidget(_label(f"Follow-ups ({len(watches)})", "ruleTitle"))
            layout.addWidget(
                _label(
                    "Keep the app open. The first match stops the checks and sends one "
                    "notification. See results in Activity → Events."
                )
            )
            saved = self._follow_ups.store if self._follow_ups else None
            for item in watches:
                row = follow_up_row.FollowUpRow(
                    item,
                    saved if isinstance(saved, AlertStore) else None,
                    agent=agents.get(item.profile_id, _NO_AGENT),
                )
                row.change_requested.connect(self._change_follow_up)
                self._watch_rows[item.watch_id] = row
                layout.addWidget(row)
            if entries:
                layout.addSpacing(3)
                layout.addWidget(_label("Event rules", "ruleTitle"))
        elif not self._skill_rows:
            layout.addWidget(
                _label("Choose what happens when an event arrives while the app is open.")
            )
        if not entries and not watches and not self._skill_rows:
            sample = QFrame()
            sample.setObjectName("ruleCard")
            example = QVBoxLayout(sample)
            example.setContentsMargins(16, 16, 16, 16)
            example.addWidget(_label("Example", "step"))
            example.addWidget(_label("When a PDF finishes downloading", "ruleTitle"))
            example.addWidget(_label("Then keep it in Activity for review."))
            layout.addWidget(sample)
        for rule in entries:
            layout.addWidget(self._card(rule))
        if not network_events.available() or not scheduled_events.available():
            layout.addWidget(
                _label(
                    "More triggers are available with a build of roomkit-tools that supports "
                    "network events and reminders."
                )
            )
        layout.addStretch()
        self._page(page, False)

    def _refresh_skill_tasks(self) -> None:
        if not self.isVisible() or self.form is not None:
            return
        opened = {k for k, v in self._skill_rows.items() if v.more.isChecked()}
        offset = self._scroll.verticalScrollBar().value()
        self._overview()
        for key in opened.intersection(self._skill_rows):
            self._skill_rows[key].more.setChecked(True)
        self._scroll.verticalScrollBar().setValue(offset)

    def _change_skill_task(self, row: dict, action: str, button: KeyboardButton) -> None:
        if not self._skill_tasks or (action == "remove" and not _confirmed(button)):
            return
        try:
            self._skill_tasks.commit(
                TaskReview(key=row["automation_id"], change=local_change(row, action))
            )
        except (OSError, ValueError, RuntimeError, sqlite3.Error, ImportError):
            self.warning.setText(
                "Check the agent’s skill and source permissions, then reopen Automations."
            )

    def _refresh_follow_ups(self, key: str) -> None:
        if not self.isVisible() or self.form is not None or self._follow_ups is None:
            return
        try:
            item = self._follow_ups.store.get(key)
        except (OSError, sqlite3.Error, ValueError):
            self.warning.setText("Saved follow-ups are unavailable.")
            return
        if item and key in self._watch_rows:
            self._watch_rows[key].refresh(item)
            return
        offset = self._scroll.verticalScrollBar().value()
        self._overview()
        self._scroll.verticalScrollBar().setValue(offset)

    def _change_follow_up(self, item: FollowUp, action: str, button: KeyboardButton) -> None:
        if self._follow_ups is None:
            return
        if action == "remove" and not _confirmed(button):
            return
        try:
            self._follow_ups.change(item, action)
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            self.warning.setText("Could not update the follow-up. Reopen Automations to retry.")

    def _card(self, rule: Rule) -> QFrame:
        card = QFrame()
        card.setObjectName("ruleCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 8)
        layout.setSpacing(5)
        title, action, info = rule.summary(self._destinations)
        layout.addWidget(_label(f"When  ·  {title}", "ruleTitle"))
        layout.addWidget(_label(f"Then  ·  {action}", "ruleAction"))
        if info:
            layout.addWidget(_label(info))
        actions = QHBoxLayout()
        edit = _button("Edit", "editRule")
        self._edit_buttons[rule.channel] = edit
        edit.setAccessibleName(f"Edit {title}")
        edit.setEnabled(trigger_available(rule.trigger))
        edit.clicked.connect(partial(self._edit, rule))
        actions.addWidget(edit)
        actions.addStretch()
        remove = _button("Remove", "removeRule")
        remove.setAccessibleName(f"Remove {title}")
        remove.clicked.connect(partial(self._remove, rule, remove))
        actions.addWidget(remove)
        layout.addLayout(actions)
        return card

    def _edit(self, existing: Rule | None, *, direct: bool = False) -> None:
        self._direct_edit = direct
        self._overview_offset = self._scroll.verticalScrollBar().value()
        triggers = [
            t for t in TRIGGERS if t in self._triggers or (existing and t == existing.trigger)
        ]
        self.form = RuleForm(existing, triggers, self._destinations)
        self._page(self.form, True)
        self.form.when.setFocus()

    def _save(self) -> None:
        if self.form is None:
            return
        try:
            rule = self.form.result()
            rule.save(previous=self.form.existing)
        except ValueError as exc:
            self.warning.setText(str(exc))
            return
        self.saved.emit()
        self.go_back()

    def _remove(self, rule: Rule, button: KeyboardButton) -> None:
        if not _confirmed(button):
            return
        rule.save(remove=True)
        self.saved.emit()
        self._overview()

    def _styles(self, c: dict[str, str]) -> str:
        return (
            super()._styles(c)
            + follow_up_row.styles(c)
            + (
                "QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }"
                "QWidget#taskOptions { background: transparent; }"
                f"QFrame#ruleCard, QFrame#settingsCard {{ background: {c['surface']};"
                f"border: 1px solid {c['border']}; border-radius: 10px; }}"
                f"QLabel#hint, QLabel#settingsHint {{ color: {c['muted']}; }}"
                f"QLabel#step, QLabel#ruleAction {{ color: {c['accent']}; font-weight: 600; }}"
                f"QLabel#settingsFeedback {{ color: {c['warning']}; }}"
                "QLabel#ruleTitle { font-size: 14px; font-weight: 600; }"
                f"QPushButton#primaryAction, QPushButton#secondary {{ background: {c['selected']};"
                f"color: {c['accent']}; text-align: center; min-height: 20px; }}"
                f"QComboBox, QDateTimeEdit, QSpinBox {{ background: {c['surface']};"
                f"border: 1px solid {c['outline']}; color: {c['text']}; border-radius: 7px;"
                "padding: 7px 10px; min-height: 20px; }"
                f"QCheckBox {{ background: transparent; color: {c['text']}; padding: 6px; }}"
                f"QPlainTextEdit {{ background: {c['surface']}; border: 1px solid {c['outline']};"
                f" color: {c['text']}; border-radius: 7px; padding: 6px; }}"
                f"QFrame#settingsRow {{ background: transparent; border: none; }}"
                f"QLabel#settingsFeedback[tone=neutral] {{ color: {c['muted']}; }}"
            )
        )
