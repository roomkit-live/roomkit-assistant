"""Controls and local delivery history for one approved search."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from roomkit_assistant.alert_channels import AlertStore
from roomkit_assistant.skill_tasks.model import criteria, daily, local_time
from roomkit_assistant.skill_tasks.search import Brief, Result
from roomkit_assistant.skill_tasks.sources import Source
from roomkit_assistant.skill_tasks.store import Row
from roomkit_assistant.widgets.alert_options import AlertButton
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.thinking_indicator import ThinkingIndicator


def _label(text: str, style: str = "hint") -> QLabel:
    label = QLabel(text)
    label.setObjectName(style)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


class SkillTaskRow(QFrame):
    change_requested = Signal(object, str, object)

    def __init__(
        self,
        row: Row,
        messages: dict[str, list[Result]],
        sources: dict[str, list[Source]],
        store: AlertStore | None = None,
        *,
        agent: str = "",
    ) -> None:
        super().__init__()
        self.setObjectName("ruleCard")
        self.row = row
        rule = row["proposal"]
        filters = criteria(rule)
        state = row["state"]
        layout = QVBoxLayout(self)
        layout.setSpacing(6)
        layout.addWidget(_label(f"{state.capitalize()}  ·  {rule['title']}", "ruleTitle"))
        layout.addWidget(_label(filters.preview.target, "ruleAction"))
        timing = daily(rule)
        layout.addWidget(_label(f"{agent} · {timing}" if agent else timing))
        if state == "active" and row["next_run"]:
            stamp = "Queued" if row["run_requested"] else local_time(row["next_run"])
            layout.addWidget(_label(f"Next check  ·  {stamp}"))
        history = row.get("history", [])
        if state == "running":
            layout.addWidget(ThinkingIndicator("Checking now", inset=0))
        elif history:
            layout.addWidget(_label(history[-1]["summary"]))
        actions = QHBoxLayout()
        self.check = self.action("Check now", "run_now")
        self.check.setEnabled(state == "active" and not row["run_requested"])
        self.toggle = (
            self.action("Resume", "resume") if state == "paused" else self.action("Pause", "pause")
        )
        self.toggle.setEnabled(state in ("paused", "active"))
        self.more = KeyboardButton("Details")
        self.more.setCheckable(True)
        for button in (self.check, self.toggle, self.more):
            actions.addWidget(button)
        layout.addLayout(actions)
        panel = QWidget()
        panel.hide()
        self.more.toggled.connect(panel.setVisible)
        details = QVBoxLayout(panel)
        details.setContentsMargins(0, 4, 0, 0)
        if store:
            self.alerts = AlertButton(
                store,
                row["automation_id"],
                rule["title"],
                agenda="get_agenda" in rule["allowed_tools"],
            )
            details.addWidget(self.alerts)
        details.addWidget(_label(filters.preview.details))
        details.addWidget(_label(filters.plan))
        for attempt in reversed(history):
            stamp = local_time(attempt["finished"])
            details.addWidget(_label(f"{stamp}  ·  {attempt['summary']}"))
            for match in messages.get(attempt["started"], []):
                details.addWidget(_label(match.label, "ruleAction"))
                if isinstance(match, Brief):
                    continue
                link = KeyboardButton("Open source  ↗")
                link.setToolTip(match.url)
                link.setObjectName("listingLink")
                link.clicked.connect(
                    lambda _checked=False, url=match.url: QDesktopServices.openUrl(QUrl(url))
                )
                details.addWidget(link)
            pages = sources.get(attempt["started"], [])
            if pages:
                self._add_sources(details, pages)
        self.remove = self.action("Remove", "remove")
        self.remove.setEnabled(state != "running")
        details.addWidget(self.remove)
        layout.addWidget(panel)

    def _add_sources(self, layout: QVBoxLayout, pages: list[Source]) -> None:
        toggle = KeyboardButton(f"Sources ({len(pages)})")
        toggle.setCheckable(True)
        layout.addWidget(toggle)
        log = QPlainTextEdit()
        log.setReadOnly(True)
        log.setAccessibleName("Search sources")
        log.setPlainText(
            "\n\n".join(
                f"{page.site or 'Web search'}  ·  {page.status}\n{page.url}".rstrip()
                for page in pages
            )
        )
        log.setFixedHeight(log.fontMetrics().lineSpacing() * min(9, len(pages) * 3 + 1))
        log.hide()
        toggle.toggled.connect(log.setVisible)
        layout.addWidget(log)

    def action(self, label: str, action: str) -> KeyboardButton:
        button = KeyboardButton(label)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda: self.change_requested.emit(self.row, action, button))
        return button
