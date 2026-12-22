"""A proposal can only be committed by its own unexpired review dialog."""

from __future__ import annotations

import sqlite3

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QMessageBox, QWidget
from shiboken6 import isValid

from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.settings import load_settings
from roomkit_assistant.skill_tasks import custom
from roomkit_assistant.skill_tasks.briefing import Criteria as Briefing
from roomkit_assistant.skill_tasks.model import (
    TaskReview,
    criteria,
    daily,
    grants,
    profile_settings,
)
from roomkit_assistant.skill_tasks.service import SkillTasks
from roomkit_assistant.task_model import model_label
from roomkit_assistant.widgets.alert_options import review_options
from roomkit_assistant.widgets.dialogs import open_dialog
from roomkit_assistant.widgets.thinking_indicator import ThinkingIndicator


def explain(card: TaskReview) -> str:
    if card.action == "remove":
        return "Delete this task and its saved results from this device?"
    if card.action == "pause":
        return "Stop daily checks until you resume."
    filters = criteria(card.rule)
    if isinstance(filters, custom.Criteria):
        scoped = profile_settings(load_settings(), card.profile_id or "conversation")
        allowed = grants(scoped)
        if not allowed.permits(filters.skill, filters.tools, filters.revision):
            return "This skill or its permissions changed. Request a new schedule."
        resources = allowed.local[filters.skill].resources(filters.tools)
        timing = (
            "Run now and share the result here. " if card.action in ("create", "run_now") else ""
        )
        return (
            f"{resources}\nTask · {filters.task}\n\n{timing}Run daily while the app is open. "
            "Allowed operations can run without asking again. Review requests appear in Activity. "
            f"The Tasks model ({model_label()}) receives the skill and tool results. "
            "The last 32 reports are stored locally and available to this agent."
        )
    if isinstance(filters, Briefing):
        lines = ["Prepare a daily briefing while the app is open."]
        if card.action in ("create", "run_now"):
            lines.append("Share today's briefing in this conversation now.")
        if filters.include_agenda:
            lines.append("Read today's calendar. Event times and titles appear in the briefing.")
        if filters.weather_location:
            lines.append(f"Send {filters.weather_location} to the selected weather service.")
        if filters.query:
            lines.append(f"Public query · {filters.plan}")
            lines.append(
                "Your search service receives one query per site. Up to five public pages "
                "go to the Tasks model "
                f"({model_label()}). Charges may apply."
            )
        lines.append(
            "Save the last 32 checks locally. Briefings appear in Activity and on "
            "the home screen. The conversation model can read saved results."
        )
        return "\n".join(lines)
    timing = {
        "create": "Search now and share the first results in this conversation. Then check daily.",
        "run_now": "Report new results in this conversation. Keep the daily schedule.",
        "resume": "Resume daily checks.",
        "update": "Replace this schedule. New criteria start with a silent baseline.",
    }[card.action]
    return (
        f"{timing} Keep the app open. View all results in Automations. "
        "Only new matches trigger daily notifications.\n\n"
        f"Search query  ·  {filters.plan}\n"
        "Your search service receives one query per site. Up to five public pages and matching "
        f"criteria go to the Tasks model ({model_label()}). Charges may apply. "
        "The last 32 checks are saved locally. The conversation model can read saved results."
    )


class TaskButton(Panel):
    reviewed = Signal(object, str, object)
    data: TaskReview
    private = True
    header_icon = "clock"
    color = "#abe9d7"
    tint = "#284953"
    manager: SkillTasks | None = None
    dialog: QMessageBox | None = None
    outcome = ""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.checking = ThinkingIndicator("Checking now", inset=0)
        self.checking.setParent(self)
        self.checking.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.checking.hide()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.checking.adjustSize()
        self.checking.move(
            round(self.width() * 0.06), round(self.height() * 0.87 - self.checking.height() / 2)
        )

    def close_review(self) -> None:
        if self.dialog is not None:
            box, self.dialog = self.dialog, None
            box.reject()

    def display(self, data: TaskReview) -> None:
        self.close_review()
        self.outcome = ""
        self.checking.hide()
        super().display(data)

    def summary(self) -> str:
        label = self.outcome or "Review required"
        return f"{criteria(self.data.rule).preview.target}. {daily(self.data.rule)}. {label}"

    def draw(self, c: Canvas) -> None:
        rule = criteria(self.data.rule).preview
        timing = daily(self.data.rule, compact=True)
        c.text(f"{timing} · {rule.location}", 0.06, 0.32, 0.88, 0.95, MUTED)
        c.text(rule.headline, 0.06, 0.51, 0.88, 1.24, bold=True)
        c.text(rule.caption, 0.06, 0.70, 0.88, 0.9, MUTED)
        if not self.checking.isHidden():
            return
        c.text(
            self.outcome or f"Review  ·  {self.data.action_label}  ›",
            0.06,
            0.87,
            0.88,
            1,
            self.color,
            bold=True,
        )

    def present(self, current: bool) -> None:
        super().present(current)
        if not self.outcome:
            self.setCursor(Qt.PointingHandCursor)

    def activate(self) -> None:
        if self.current:
            self.interacted.emit()
            self.review()

    def review(self, *, compact: bool = False) -> None:
        if self.dialog or self.outcome or not self.manager:
            return
        card = self.data
        rule = criteria(card.rule).preview
        self.dialog = box = QMessageBox(self)
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.setWindowTitle("Review scheduled skill")
        box.setTextFormat(Qt.PlainText)
        box.setText(f"{card.title}\n{daily(card.rule)}\n{rule.target}\n{rule.details}")
        box.setInformativeText(explain(card))
        confirm = box.addButton(card.action_label, QMessageBox.AcceptRole)
        box.setStandardButtons(QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)

        approval = review_options(
            box,
            self.manager.store,
            card.action,
            card.key,
            agenda="get_agenda" in card.rule["allowed_tools"],
        )

        def finish() -> None:
            if self.dialog is not box:
                return
            self.dialog = None
            if (
                not self.manager
                or card is not self.data
                or box.clickedButton() is None
                or (not compact and (not self.current or not self.isVisible()))
            ):
                return
            report = None
            outcome = "cancelled"
            if box.clickedButton() is confirm:
                try:
                    with approval():
                        report = self.manager.commit(card)
                    outcome = "approved"
                except (OSError, sqlite3.Error):
                    outcome = "storage_error"
                except (RuntimeError, ValueError):
                    outcome = "failed"
            self.outcome = {
                "approved": "Approved",
                "cancelled": "Cancelled",
                "storage_error": "Local storage error. Check Automations.",
                "failed": "Change failed. Check Automations.",
            }[outcome]
            if report is not None:
                self.outcome = "Checking now…"
                self.checking.show()

                def settled(result) -> None:
                    if isValid(self) and self.data is card:
                        self.checking.hide()
                        self.outcome = (
                            "Check interrupted"
                            if result.cancelled()
                            else result.result()["summary"]
                        )
                        self.present(self.current)

                report.add_done_callback(settled)
            self.present(self.current)
            self.reviewed.emit(card, outcome, report)

        box.finished.connect(finish)
        open_dialog(box)
