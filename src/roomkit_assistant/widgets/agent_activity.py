"""Events, conversation tasks and coding tasks from this app run."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.conversation_tasks import ConversationTask
from roomkit_assistant.theme_live import bind_theme, themed_style
from roomkit_assistant.widgets.acp_permission import ACPPermissions
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.event_inbox import EventInbox
from roomkit_assistant.widgets.sliding_panel import SlidingPanel
from roomkit_assistant.widgets.task_form import TaskForm
from roomkit_assistant.widgets.tool_activity import ActivityIcon, ElidedLabel

if TYPE_CHECKING:
    from roomkit_assistant.acp_agents import ACPTask

_STATUS = {"completed": "Completed", "failed": "Failed", "cancelled": "Cancelled"}


def _target(task: ACPTask | ConversationTask) -> str:
    return task.title if isinstance(task, ConversationTask) else task.project.name


class AgentActivityButton(KeyboardButton):
    def __init__(self) -> None:
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_LayoutUsesWidgetRect)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(12, 7, 12, 7)
        self._layout.setSpacing(2)
        header = QHBoxLayout()
        header.setSpacing(6)
        self.indicator = ActivityIcon(self)
        self.title = ElidedLabel("", self)
        self.summary = ElidedLabel("", self)
        self.summary.setObjectName("activitySummary")
        action = QLabel("View activity ›", self)
        action.setObjectName("activityAction")
        for child in (self.indicator, self.title, action, self.summary):
            child.setAttribute(Qt.WA_TransparentForMouseEvents)
        header.addWidget(self.indicator)
        header.addWidget(self.title, 1)
        header.addWidget(action)
        self._layout.addLayout(header)
        self._layout.addWidget(self.summary)
        themed_style(
            self,
            lambda c: (
                f"QPushButton {{ background: {c['BG_SECONDARY']}; border: 1px solid transparent;"
                " border-radius: 12px; padding: 0; }"
                f"QPushButton:hover {{ background: {c['BG_TERTIARY']}; }}"
                'QPushButton[keyboardFocus="true"] {'
                f" border-color: {c['ACCENT_BRAND']}; }}"
                f"QLabel {{ background: transparent; color: {c['TEXT_PRIMARY']}; }}"
                f"QLabel#activitySummary {{ color: {c['TEXT_SECONDARY']}; }}"
                f"QLabel#activityAction {{ color: {c['ACCENT_BRAND']}; }}"
            ),
        )
        self.hide()

    def sizeHint(self) -> QSize:  # noqa: N802
        return self._layout.totalSizeHint()


class _ActivityTab(KeyboardButton):
    """Keep the title centered as the count changes on its right."""

    def __init__(self, title: str) -> None:
        super().__init__(title)
        self.setObjectName("activityTab")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.badge = QLabel(self)
        self.badge.setObjectName("activityCount")
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setFixedHeight(20)
        self.badge.setMinimumWidth(20)
        self.badge.setAttribute(Qt.WA_TransparentForMouseEvents)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 9, 0)
        row.addStretch()
        row.addWidget(self.badge)

    def set_count(self, count: int) -> None:
        self.badge.setText(str(count))
        self.badge.setVisible(count > 0)
        self.setAccessibleName(f"{self.text()}, {count}" if count else self.text())


class AgentActivity(SlidingPanel):
    cancel_requested = Signal(str)

    def __init__(
        self, parent: QWidget, approvals: ACPPermissions, link: AgentActivityButton
    ) -> None:
        super().__init__("Activity", parent, from_right=True)
        self._approvals = approvals
        self._link = link
        self._items: dict[str, QTreeWidgetItem] = {}
        self._unread_tasks: set[str] = set()
        self._link.clicked.connect(self._show_active)

        tabs = QHBoxLayout()
        tabs.setContentsMargins(6, 0, 6, 10)
        self.events_tab = _ActivityTab("Events")
        self.tasks_tab = _ActivityTab("Agent tasks")
        tabs.addWidget(self.events_tab, 1)
        tabs.addWidget(self.tasks_tab, 1)
        self.body.addLayout(tabs)
        self.events_tab.clicked.connect(lambda: self._switch(False))
        self.tasks_tab.clicked.connect(lambda: self._switch(True))
        self.events_tab.setChecked(True)
        self.inbox = EventInbox()
        self.inbox.changed.connect(self._show_content)
        self.body.addWidget(self.inbox, 1)
        self.empty = QLabel()
        self.empty.setWordWrap(True)
        self.empty.setContentsMargins(28, 0, 28, 0)
        self.empty.setAlignment(Qt.AlignCenter)
        self.body.addWidget(self.empty, 1)
        self.new_rule = KeyboardButton("Set up an automation")
        self.new_rule.setObjectName("primaryAction")
        self.new_rule.setCursor(Qt.PointingHandCursor)
        self.body.addWidget(self.new_rule, 0, Qt.AlignHCenter)
        self.tasks = QWidget()
        task_layout = QVBoxLayout(self.tasks)
        task_layout.setContentsMargins(0, 0, 0, 0)
        self.body.addWidget(self.tasks, 1)
        self.table = QTreeWidget()
        self.table.setAccessibleName("Tasks this app session")
        self.table.setHeaderLabels(["Task", "Target", "Status"])
        self.table.setRootIsDecorated(False)
        self.table.setItemsExpandable(False)
        self.table.setUniformRowHeights(True)
        header = self.table.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.resizeSection(1, 78)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        task_layout.addWidget(self.table, 3)
        self.detail = QPlainTextEdit()
        self.detail.setAccessibleName("Selected task and result")
        self.detail.setReadOnly(True)
        task_layout.addWidget(self.detail, 2)
        self.review = KeyboardButton("Review request")
        self.review.setObjectName("reviewRequest")
        self.review.setCursor(Qt.PointingHandCursor)
        self.review.clicked.connect(self._review)
        task_layout.addWidget(self.review)
        self.stop_task = KeyboardButton("Stop task")
        self.stop_task.setCursor(Qt.PointingHandCursor)
        self.stop_task.clicked.connect(self._cancel)
        task_layout.addWidget(self.stop_task)
        self.form = TaskForm()
        self.body.addWidget(self.form, 1)
        self.form.hide()
        self.form.cancel.clicked.connect(self.close_form)
        self.new_task = KeyboardButton("New task")
        self.new_task.setCursor(Qt.PointingHandCursor)
        self.new_task.setObjectName("primaryAction")
        self.body.addWidget(self.new_task, 0, Qt.AlignHCenter)
        self.table.currentItemChanged.connect(self._selection)
        self._approvals.changed.connect(self._refresh)
        self._approvals.task_requested.connect(self._show_task)
        self._refresh()
        bind_theme(self, self._render_theme)

    def open_activity(self) -> None:
        self._switch(bool(self._items) and not self.inbox.items.count())
        self.present()
        self._show_content()

    def _switch(self, tasks: bool) -> None:
        self.tasks_tab.setChecked(tasks)
        self.events_tab.setChecked(not tasks)
        self.form.hide()
        self._show_content()

    def open_form(self, rooms: dict[str, str], selected: str) -> None:
        self.form.prepare(rooms, selected)
        self.form.show()
        self._show_content()
        self.form.instruction.setFocus()

    def close_form(self, task_id: str = "") -> None:
        self.form.hide()
        if task_id in self._items:
            self.table.setCurrentItem(self._items[task_id])
        self._show_content()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._update_task_badge()

    def _update_task_badge(self) -> None:
        item = self.table.currentItem()
        if self._opening and self.tasks.isVisible() and item is not None:
            task = item.data(0, Qt.UserRole)
            if task and task.id in self._unread_tasks:
                self._unread_tasks.remove(task.id)
                font = item.font(0)
                font.setBold(False)
                item.setFont(0, font)
        self.tasks_tab.set_count(len(self._unread_tasks))

    def _show_content(self) -> None:
        tasks = self.tasks_tab.isChecked()
        events = self.inbox.items.count()
        self.events_tab.set_count(events)
        editing = not self.form.isHidden()
        self.new_task.setVisible(tasks and not editing)
        self.tasks.setVisible(tasks and bool(self._items) and not editing)
        self._update_task_badge()
        self.inbox.setVisible(not tasks and bool(events))
        self.empty.setVisible(not editing and not (self._items if tasks else events))
        self.new_rule.setVisible(not tasks and not events)
        self.empty.setText(
            "Run a task in a saved conversation. You can keep chatting while it works."
            if tasks
            else "No events yet.\nNew files, devices and reminders appear here while the app runs."
        )
        if not tasks and self.isVisible():
            self.inbox.mark_read()

    def update_task(self, task: ACPTask | ConversationTask) -> None:
        item = self._items.get(task.id)
        if item is None:
            item = QTreeWidgetItem()
            self._items[task.id] = item
            self.table.insertTopLevelItem(0, item)
        item.setData(0, Qt.UserRole, task)
        item.setText(0, " ".join(task.instruction.split()))
        item.setToolTip(0, task.instruction)
        item.setText(1, _target(task))
        item.setToolTip(
            1, task.title if isinstance(task, ConversationTask) else task.project.label
        )
        if self.table.currentItem() is None:
            self.table.setCurrentItem(item)
        self._refresh()

    def forget(self, room: str) -> None:
        self.inbox.forget(room)
        for key, item in list(self._items.items()):
            if item.data(0, Qt.UserRole).room == room:
                del self._items[key]
                self._unread_tasks.discard(key)
                self.table.takeTopLevelItem(self.table.indexOfTopLevelItem(item))
        self._refresh()

    def _show_active(self) -> None:
        active = [
            item
            for item in reversed(self._items.values())
            if item.data(0, Qt.UserRole).status == "running"
        ]
        if active:
            waiting = next(
                (
                    item
                    for item in active
                    if self._approvals.for_task(item.data(0, Qt.UserRole).id)
                ),
                active[0],
            )
            self.table.setCurrentItem(waiting)
        self._switch(True)
        self.present(self._link)

    def _show_task(self, task_id: str) -> None:
        if item := self._items.get(task_id):
            self.table.setCurrentItem(item)
            self._switch(True)
            self.present()

    def _refresh(self) -> None:
        active = []
        working = False
        for item in self._items.values():
            task = item.data(0, Qt.UserRole)
            status = _STATUS.get(task.status, task.status)
            if task.status == "running":
                active.append(task)
                status = "Needs approval" if self._approvals.for_task(task.id) else "Working"
                working |= status == "Working"
            # Count a new task or status, not every progress update or repaint.
            if item.text(2) != status:
                self._unread_tasks.add(task.id)
                font = item.font(0)
                font.setBold(True)
                item.setFont(0, font)
                item.setText(2, status)
        self._link.setVisible(bool(active) and (working or len(active) > 1))
        if active:
            if len(active) == 1:
                task = active[0]
                title = f"{_target(task)} · {self._items[task.id].text(2)}"
                summary = " ".join(task.instruction.split())
            else:
                title = f"{len(active)} active tasks"
                summary = " · ".join(_target(task) for task in active)
            self._link.indicator.set_status("running" if working else "waiting")
            self._link.title.set_full_text(title)
            self._link.summary.set_full_text(summary)
            self._link.summary.setVisible(not self._approvals.count() or len(active) > 1)
            self._link.setAccessibleName(f"Agent activity. {title}. {summary}")
            self._link.setToolTip(summary)
        self._show_content()
        self._selection()

    def _selection(self) -> None:
        self._update_task_badge()
        item = self.table.currentItem()
        self.detail.setVisible(item is not None)
        if item is None:
            self.detail.clear()
            self.review.hide()
            self.stop_task.hide()
            return
        task = item.data(0, Qt.UserRole)
        status = item.text(2)
        if task.steps:
            status += f" · {task.steps} action{'s' if task.steps != 1 else ''} reported"
        if isinstance(task, ConversationTask):
            target, model = task.title, task.model or "Not started"
        else:
            target = task.project.label
            model = task.model.label if task.model else "Not reported"
        text = f"{target} · {status}\nModel at start · {model}\n\n{task.instruction}"
        if isinstance(task, ConversationTask) and task.trigger:
            text += f"\n\nTriggered by · {task.trigger}"
        if task.last_action:
            text += f"\n\nLast reported action · {task.last_action}"
        if task.output:
            text += f"\n\n{task.output}"
        if self.detail.toPlainText() != text:
            self.detail.setPlainText(text)
        self.review.setVisible(self._approvals.for_task(task.id) is not None)
        self.stop_task.setVisible(isinstance(task, ConversationTask) and task.status == "running")

    def _cancel(self) -> None:
        if item := self.table.currentItem():
            self.cancel_requested.emit(item.data(0, Qt.UserRole).id)

    def _review(self) -> None:
        item = self.table.currentItem()
        if item is not None and (card := self._approvals.for_task(item.data(0, Qt.UserRole).id)):
            self.dismiss(immediate=True)
            self._approvals.setCurrentWidget(card)
            card.setFocus()

    def _styles(self, c: dict[str, str]) -> str:
        return super()._styles(c) + (
            f"QPushButton#activityTab {{ text-align: center; background: {c['soft']}; }}"
            f"QLabel#activityCount {{ background: {c['accent']}; color: {c['surface']};"
            " border-radius: 10px; padding: 0 5px; font-size: 11px; font-weight: 600; }"
            f"QPushButton#activityTab:checked, QPushButton#primaryAction {{"
            f"background: {c['selected']}; color: {c['accent']}; text-align: center; }}"
            f"QLabel#subtle {{ color: {c['muted']}; font-size: 11px; }}"
            "QWidget#taskForm { background: transparent; }"
            "QWidget#taskForm QPushButton#primaryAction { min-height: 20px; }"
            f"QLabel#taskError {{ color: {c['error']}; }}"
            f"QLabel#taskHint {{ color: {c['muted']}; }}"
            f"QComboBox {{ background: {c['surface']}; border: 1px solid {c['outline']};"
            f" color: {c['text']}; border-radius: 7px; padding: 7px 10px; min-height: 20px; }}"
            f"QCheckBox {{ background: transparent; color: {c['text']}; }}"
            "QPushButton#primaryAction:disabled {"
            f" background: {c['soft']}; color: {c['muted']}; }}"
            f"QListWidget#eventList {{ border: none; background: transparent; color: {c['text']};"
            "font-size: 13px; outline: none; }"
            f"QTreeWidget, QPlainTextEdit {{ background: {c['surface']}; color: {c['text']};"
            f" border: 1px solid {c['border']}; border-radius: 8px; }}"
            f"QHeaderView::section {{ background: {c['soft']}; color: {c['muted']};"
            " border: none; padding: 6px 4px; }"
            "QTreeWidget::item { padding: 7px 2px; }"
            f"QTreeWidget::item:selected {{ background: {c['selected']}; color: {c['text']}; }}"
            "QPlainTextEdit { padding: 8px; margin-top: 8px; }"
            "QPlainTextEdit#eventDetail { padding: 4px; margin-top: 0; font-size: 12px;"
            "background: transparent; border: none; }"
            f"QPushButton#reviewRequest {{ background: {c['selected']}; color: {c['accent']};"
            " margin-top: 6px; padding: 8px 12px; }"
        )
