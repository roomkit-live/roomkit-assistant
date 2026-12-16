"""Display a saved watch or review a pending change on this device."""

from __future__ import annotations

import sqlite3

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QMessageBox

from roomkit_assistant.cards.follow_up.model import ACTIONS, FollowUpCard
from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.follow_ups import stock
from roomkit_assistant.follow_ups.model import FollowUp
from roomkit_assistant.follow_ups.service import FollowUps
from roomkit_assistant.task_model import model_label
from roomkit_assistant.widgets.alert_options import review_options
from roomkit_assistant.widgets.dialogs import open_dialog


def review_text(data: FollowUpCard) -> str:
    rule = data.request
    if data.action == "remove":
        return "Delete this follow-up and its saved check history from this device?"
    if data.action == "pause":
        return "Stop checking until you resume. The original end date stays the same."
    if rule.backend == stock.BACKEND:
        sharing = (
            f"Checks send the ticker and exchange to {rule.provider} and use API credits "
            "even when closed. Alerts use regular-session prices up to 20 minutes old. "
            "Price moves between checks can be missed."
        )
    elif rule.backend == "web":
        sharing = (
            "Each check sends the measurement and public page text to the Tasks model "
            f"({model_label()}). Usage charges may apply."
        )
    else:
        sharing = f"Checks send the city to {rule.provider} for current conditions."
    if data.action == "check_now":
        timing = (
            "Run one extra check now. Keep the existing schedule unless the condition matches."
        )
    elif data.action == "update" and data.before:
        old = data.before.proposal
        timing = (
            f"Previously  ·  {old.title}  ·  {old.target}  ·  {old.cadence}\n"
            f"New schedule  ·  {rule.cadence} from the original start. "
            + ("Check now." if data.before.state == "active" else "Stay paused.")
        )
    elif data.action == "resume":
        timing = f"Check now and resume. {rule.cadence} from the original start."
    else:
        timing = f"Check now. {rule.cadence} ({rule.planned_checks:,} scheduled)."
    return (
        f"{timing} Keep the app open for checks.\n\n"
        "The first match stops the checks and sends one notification. "
        "See the result in Activity → Events.\n\n"
        f"{sharing} Automations keeps up to 32 checks locally. "
        "The assistant can read them on request."
    )


class FollowUpButton(Panel):
    reviewed = Signal(object, str)
    data: FollowUpCard
    private = True
    header_icon = "clock"
    color = "#abe9d7"
    tint = "#284953"
    manager: FollowUps | None = None
    item: FollowUp | None = None
    error = ""
    dialog: QMessageBox | None = None

    def bind(self, manager: FollowUps) -> None:
        self.manager = manager
        manager.changed.connect(self._refresh)

    def close_review(self) -> None:
        """Replacing or retiring the card is not a user decision."""
        if self.dialog:
            box, self.dialog = self.dialog, None
            box.reject()

    def display(self, data: FollowUpCard) -> None:
        self.close_review()
        self.data = data
        self.page = 0
        self._refresh(data.key)
        if data.action == "history" and self.pages() > 1:
            self.page = 1
            self.present(self.current)

    def _refresh(self, key: str) -> None:
        if not self.data:
            return
        selected = self.data.listing[self.page] if self.data.listing else self.data.key
        if key != selected:
            return
        self.error = ""
        self.item = None
        try:
            if self.manager is not None:
                self.item = self.manager.store.get(key)
        except (OSError, sqlite3.Error, ValueError):
            self.error = "Storage unavailable"
        if self.item and self.item != self.data.before:
            self.data = FollowUpCard(
                action="status",
                request=self.item.proposal,
                before=self.item,
                listing=self.data.listing,
            )
        self.page = min(self.page, self.pages() - 1)
        self.present(self.current)

    @property
    def state(self) -> str:
        if self.error or self.manager is None:
            return "unavailable"
        if self.data.pending(self.item):
            return "proposed"
        if self.data.action == "cancelled" and self.item is None:
            return "cancelled"
        return self.item.state if self.item else "removed"

    def turn(self, delta: int) -> None:
        if not self.data.listing:
            super().turn(delta)
        elif self.current:
            self.page = (self.page + delta) % self.pages()
            self.interacted.emit()
            self._refresh(self.data.listing[self.page])

    def pages(self) -> int:
        if self.data and self.data.listing:
            return len(self.data.listing)
        return (
            1 + (len(self.item.history) + 2) // 3 if self.item and self.state != "proposed" else 1
        )

    def present(self, current: bool) -> None:
        super().present(current)
        if self.state == "proposed":
            self.setCursor(Qt.PointingHandCursor)

    def summary(self) -> str:
        rule = self.data.request
        if self.state == "proposed":
            return f"{rule.host}. {rule.target}. {rule.cadence}. Review to confirm."
        if self.item:
            if self.page and not self.data.listing:
                return ". ".join(self._lines())
            return f"{self.state}. {self.item.reading}. {self.item.next_label}"
        return self.error or self.state

    def _lines(self) -> list[str]:
        if not self.item:
            return []
        start = 3 * (self.page - 1)
        return [
            a.label(self.item.proposal.reading_unit)
            for a in self.item.history[::-1][start : start + 3]
        ]

    def draw(self, c: Canvas) -> None:
        rule = self.data.request
        if self.page and not self.data.listing:
            c.text("Recent checks", 0.06, 0.33, 0.88, 0.94, self.color, bold=True)
            for index, line in enumerate(self._lines()):
                c.text(line, 0.06, 0.51 + 0.16 * index, 0.88, 0.93)
            return
        c.text(rule.host, 0.06, 0.32, 0.88, 0.9, MUTED)
        if self.state == "proposed":
            c.text(rule.target, 0.06, 0.51, 0.88, 1.65, bold=True)
            c.text(rule.cadence, 0.06, 0.7, 0.88, 0.95, MUTED)
            c.text(ACTIONS[self.data.action], 0.06, 0.87, 0.54, 0.88, MUTED)
            c.text("Review  ›", 0.61, 0.87, 0.33, 1, self.color, align=Qt.AlignRight, bold=True)
        elif self.item:
            c.text(self.item.reading, 0.06, 0.51, 0.88, 1.38, bold=True)
            c.text(
                f"{self.state.capitalize()}  ·  {rule.target}", 0.06, 0.70, 0.88, 0.92, self.color
            )
            detail = self.item.next_label
            if not self.item.due and self.item.checked:
                detail = f"Last check  ·  {self.item.checked.astimezone():%b %d, %H:%M}"
            c.text(detail, 0.06, 0.87, 0.88, 0.87, MUTED)
        else:
            c.text(self.error or self.state.capitalize(), 0.06, 0.6, 0.88, 1, self.color)

    def activate(self) -> None:
        if self.current and self.state == "proposed":
            self.interacted.emit()
            self.review()
        else:
            super().activate()

    def review(self, *, compact: bool = False) -> None:
        if self.state != "proposed" or self.dialog:
            return
        data = self.data
        rule = data.request
        self.dialog = box = QMessageBox(self)
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.setWindowTitle("Review follow-up")
        box.setTextFormat(Qt.PlainText)
        box.setText(f"{rule.title}\n{rule.measurement}  ·  {rule.target}\n{rule.resource}")
        box.setInformativeText(review_text(data))
        confirm = box.addButton(ACTIONS[data.action], QMessageBox.AcceptRole)
        box.setStandardButtons(QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)

        approval = review_options(
            box, self.manager.store if self.manager else None, data.action, data.key
        )

        def finished() -> None:
            if self.dialog is not box:
                return
            self.dialog = None
            if (
                not self.manager
                or box.clickedButton() is None
                or (not compact and (not self.current or not self.isVisible()))
            ):
                return
            if data is not self.data or self.state != "proposed":
                self.reviewed.emit(data, "stale")
                return
            if box.clickedButton() is not confirm:
                self.display(
                    FollowUpCard(
                        action="cancelled",
                        request=data.before.proposal if data.before else rule,
                        before=data.before,
                    )
                )
                self.reviewed.emit(data, "cancelled")
                return
            try:
                with approval():
                    if data.action == "create":
                        self.manager.approve(rule)
                    elif data.before:
                        self.manager.change(
                            data.before, data.action, rule if data.action == "update" else None
                        )
                self._refresh(data.key)
            except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
                storage_error = isinstance(exc, (OSError, sqlite3.Error))
                self.error = (
                    "Local storage error. Check Automations."
                    if storage_error
                    else "Change failed. Check Automations."
                )
                self.present(self.current)
                self.manager.failed.emit(self.error)
                self.reviewed.emit(data, "storage_error" if storage_error else "failed")
                return
            self.reviewed.emit(data, "approved")

        box.finished.connect(finished)
        open_dialog(box)
