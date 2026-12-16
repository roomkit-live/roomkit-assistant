"""A proposal can only be committed by its own unexpired review dialog."""

from __future__ import annotations

import sqlite3

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QMessageBox

from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.skill_tasks.model import ACTIONS, TaskReview, criteria, daily
from roomkit_assistant.skill_tasks.service import SkillTasks
from roomkit_assistant.task_model import model_label
from roomkit_assistant.widgets.dialogs import open_dialog


def explain(card: TaskReview) -> str:
    if card.action == "remove":
        return "Delete this task and its saved results from this device?"
    if card.action == "pause":
        return "Stop searching until you resume."
    timing = {
        "create": "Check now to establish a silent baseline, then check daily.",
        "run_now": "Check once now. Keep the daily schedule.",
        "resume": "Resume daily checks.",
        "update": "Replace this schedule. New criteria start with a silent baseline.",
    }[card.action]
    return (
        f"{timing} Keep the app open. One notification per batch of new matches. "
        "See Activity → Events for links and prices.\n\n"
        f"Search query  ·  {criteria(card.rule).query}\n"
        "Your search service receives the query. Up to five public pages and matching "
        f"criteria go to the Tasks model ({model_label()}). Charges may apply. "
        "The last 32 checks are saved locally and available to the assistant on request."
    )


class TaskButton(Panel):
    reviewed = Signal(object, str)
    data: TaskReview
    private = True
    header_icon = "clock"
    color = "#abe9d7"
    tint = "#284953"
    manager: SkillTasks | None = None
    dialog: QMessageBox | None = None
    outcome = ""

    def close_review(self) -> None:
        if self.dialog is not None:
            box, self.dialog = self.dialog, None
            box.reject()

    def display(self, data: TaskReview) -> None:
        self.close_review()
        self.outcome = ""
        super().display(data)

    def summary(self) -> str:
        label = self.outcome or "Review required"
        return f"{criteria(self.data.rule).target}. {daily(self.data.rule)}. {label}"

    def draw(self, c: Canvas) -> None:
        rule = criteria(self.data.rule)
        timing = daily(self.data.rule, compact=True)
        c.text(f"{timing} · {rule.city}", 0.06, 0.32, 0.88, 0.95, MUTED)
        c.text(rule.budget, 0.06, 0.51, 0.88, 1.24, bold=True)
        c.text(" · ".join([*rule.policies, "Fees included"]), 0.06, 0.70, 0.88, 0.9, MUTED)
        c.text(
            self.outcome or f"Review  ·  {ACTIONS[self.data.action]}  ›",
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
        rule = criteria(card.rule)
        self.dialog = box = QMessageBox(self)
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.setWindowTitle("Review scheduled search")
        box.setTextFormat(Qt.PlainText)
        box.setText(f"{card.title}\n{daily(card.rule)}\n{rule.target}\n{rule.details}")
        box.setInformativeText(explain(card))
        confirm = box.addButton(ACTIONS[card.action], QMessageBox.AcceptRole)
        box.setStandardButtons(QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)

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
            outcome = "cancelled"
            if box.clickedButton() is confirm:
                try:
                    self.manager.commit(card)
                    outcome = "approved"
                except (OSError, sqlite3.Error, RuntimeError, ValueError):
                    outcome = "failed"
            self.outcome = {
                "approved": "Approved",
                "cancelled": "Cancelled",
                "failed": "Change failed. Check Automations.",
            }[outcome]
            self.present(self.current)
            self.reviewed.emit(card, outcome)

        box.finished.connect(finish)
        open_dialog(box)
