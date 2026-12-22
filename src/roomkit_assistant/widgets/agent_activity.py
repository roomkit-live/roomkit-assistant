"""Events, conversation tasks and coding tasks from this app run."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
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
from shiboken6 import isValid

from roomkit_assistant.account_review import Approval
from roomkit_assistant.conversation_tasks import ConversationTask
from roomkit_assistant.theme_live import bind_theme, themed_style
from roomkit_assistant.widgets.acp_permission import ACPPermissions
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.event_inbox import EventInbox
from roomkit_assistant.widgets.sliding_panel import SlidingPanel
from roomkit_assistant.widgets.task_form import TaskForm
from roomkit_assistant.widgets.tool_activity import ActivityIcon, ElidedLabel
from roomkit_assistant.widgets.workspace_approval import show_approval

if TYPE_CHECKING:
    from roomkit_assistant.acp_agents import ACPTask

_STATUS = {"completed": "Completed", "failed": "Failed", "cancelled": "Cancelled"}
_FINISHED_LIMIT = 50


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
    unread_changed = Signal(int)
    tasks_changed = Signal()

    def __init__(
        self, parent: QWidget, approvals: ACPPermissions, link: AgentActivityButton
    ) -> None:
        super().__init__("Activity", parent, from_right=True)
        self.return_to_home: Callable[[], None] | None = None
        self._approvals = approvals
        self._link = link
        self._items: dict[str, QTreeWidgetItem] = {}
        self._finished: list[str] = []
        self._unread_tasks: set[str] = set()
        self._unread_count = 0
        self._link.clicked.connect(self.show_active)

        self.dismiss_all = KeyboardButton("Dismiss all")
        self.dismiss_all.setObjectName("dismissAll")
        self.dismiss_all.setCursor(Qt.PointingHandCursor)
        self.dismiss_all.clicked.connect(self._dismiss_all)
        self.heading_row.addWidget(self.dismiss_all)

        self._waiting: list[Approval] = []
        self.review_tool = KeyboardButton("")
        self.review_tool.clicked.connect(self._review_tool)
        self.review_tool.hide()
        self.body.addWidget(self.review_tool)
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
        task_layout.setContentsMargins(0, 0, 0, 10)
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
        self.form = TaskForm()
        self.body.addWidget(self.form, 1)
        self.form.hide()
        self.form.cancel.clicked.connect(self.go_back)
        self.review = KeyboardButton("Review request")
        self.review.setObjectName("reviewRequest")
        self.review.clicked.connect(self._review)
        self.stop_task = KeyboardButton("Stop task")
        self.stop_task.setObjectName("cancelAction")
        self.stop_task.clicked.connect(self._cancel)
        self.dismiss_task = KeyboardButton("Dismiss")
        self.dismiss_task.setObjectName("cancelAction")
        self.dismiss_task.setToolTip("Remove this finished task from Activity.")
        self.dismiss_task.clicked.connect(self._dismiss_task)
        self.new_task = KeyboardButton("New task")
        self.new_task.setObjectName("primaryAction")
        actions = QHBoxLayout()
        actions.setSpacing(8)
        for action in (self.review, self.stop_task, self.dismiss_task, self.new_task):
            action.setCursor(Qt.PointingHandCursor)
            action.setMinimumHeight(38)
            actions.addWidget(action, 1)
        self.body.addLayout(actions)
        self.retention = QLabel(
            f"The last {_FINISHED_LIMIT} finished tasks stay here until you quit."
        )
        self.retention.setObjectName("subtle")
        self.retention.setContentsMargins(8, 10, 8, 4)
        self.retention.setWordWrap(True)
        self.body.addWidget(self.retention)
        self.table.currentItemChanged.connect(self._selection)
        self._approvals.changed.connect(self._refresh)
        self._approvals.task_requested.connect(self.show_task)
        self._refresh()
        bind_theme(self, self._render_theme)

    def request_tool(self, request: Approval) -> None:
        if request.future.done():
            return
        self._waiting.append(request)
        request.future.add_done_callback(
            lambda _: self._update_requests() if isValid(self) else None
        )
        self._update_requests()

    def _update_requests(self) -> None:
        self._waiting = [r for r in self._waiting if not r.future.done()]
        self.review_tool.setVisible(bool(self._waiting))
        if self._waiting:
            request = self._waiting[0]
            self.review_tool.setText(f"Review tool request ({len(self._waiting)})")
            self.review_tool.setAccessibleName(f"Review {request.service} · {request.tool}")
        self._update_badges()

    def _review_tool(self) -> None:
        if self._waiting and not self._waiting[0].future.done():
            show_approval(self, self._waiting[0])

    def open_notification(self, event) -> None:
        self._switch(False, event)
        self.present()

    def open_activity(self, *, origin: QWidget | None = None) -> None:
        show_tasks = bool(self._unread_tasks) and not self.inbox.unread_count
        current = self.table.currentItem()
        if show_tasks and (
            current is None or current.data(0, Qt.UserRole).id not in self._unread_tasks
        ):
            latest = next(key for key in reversed(self._items) if key in self._unread_tasks)
            self.table.setCurrentItem(self._items[latest])
        self._switch(show_tasks or (bool(self._items) and not self.inbox.items.count()))
        self.present(origin)
        self._show_content()

    def go_back(self) -> None:
        if not self.form.isHidden():
            self.close_form()
            self.new_task.setFocus()
            return
        if self.return_to_home and not self._trail:
            self.return_to_home()
            return
        super().go_back()

    def _switch(self, tasks: bool, event=None) -> None:
        self.tasks_tab.setChecked(tasks)
        self.events_tab.setChecked(not tasks)
        # A deliberate visit starts at the latest arrival. Returning from an
        # editor resumes the same row, even if new events arrived in between.
        if not tasks:
            self.inbox.select_arrival(event)
        self.form.hide()
        self._show_content()
        if not tasks and self.inbox.isVisible():
            self.inbox.visit()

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
        self._show_content()

    def _update_badges(self) -> None:
        item = self.table.currentItem()
        if self._opening and self.tasks.isVisible() and item is not None:
            task = item.data(0, Qt.UserRole)
            if task and task.id in self._unread_tasks:
                self._unread_tasks.remove(task.id)
                font = item.font(0)
                font.setBold(False)
                item.setFont(0, font)
        self.tasks_tab.set_count(len(self._unread_tasks))
        count = self.inbox.unread_count + len(self._unread_tasks) + len(self._waiting)
        if count != self._unread_count:
            self._unread_count = count
            self.unread_changed.emit(count)

    def _show_content(self) -> None:
        tasks = self.tasks_tab.isChecked()
        events = self.inbox.items.count()
        self.events_tab.set_count(events)
        editing = not self.form.isHidden()
        self.dismiss_all.setVisible(
            not editing and (bool(self._finished) if tasks else events > 1)
        )
        self.dismiss_all.setText("Dismiss all finished" if tasks else "Dismiss all events")
        self.dismiss_all.setToolTip(
            "Dismiss all finished tasks. Active tasks and approval requests stay here."
            if tasks
            else "Dismiss all events from Activity."
        )
        self.new_task.setVisible(tasks and not editing)
        self.tasks.setVisible(tasks and bool(self._items) and not editing)
        self.retention.setVisible(not self.tasks.isHidden())
        self.inbox.setVisible(not tasks and bool(events))
        self.empty.setVisible(not editing and not (self._items if tasks else events))
        self.new_rule.setVisible(not tasks and not events)
        self.empty.setText(
            "Run a task in a saved conversation. You can keep chatting while it works."
            if tasks
            else "No events yet.\nNew files, devices and reminders appear here while the app runs."
        )
        self._selection()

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
        self._remove_tasks(
            [key for key, item in self._items.items() if item.data(0, Qt.UserRole).room == room]
        )
        self._refresh()

    def _dismiss_task(self) -> None:
        if item := self.table.currentItem():
            key = item.data(0, Qt.UserRole).id
            if key in self._finished:
                self._remove_tasks([key])
                self._refresh()

    def _dismiss_all(self) -> None:
        if self.tasks_tab.isChecked():
            self._remove_tasks(self._finished.copy())
            self._refresh()
        else:
            self.inbox.dismiss_all()

    def _remove_tasks(self, keys: list[str]) -> None:
        # Avoid marking intermediate selections read as Qt moves between deleted rows.
        with QSignalBlocker(self.table):
            for key in keys:
                item = self._items.pop(key)
                self._unread_tasks.discard(key)
                if key in self._finished:
                    self._finished.remove(key)
                self.table.takeTopLevelItem(self.table.indexOfTopLevelItem(item))
            if self.table.currentItem() is None and (first := self.table.topLevelItem(0)):
                self.table.setCurrentItem(first)

    def show_active(self) -> None:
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

    def task_snapshot(self) -> list[ACPTask | ConversationTask]:
        """Share the same immutable tasks, in arrival order, with the full-screen home."""
        return [item.data(0, Qt.UserRole) for item in self._items.values()]

    def show_task(self, task_id: str) -> None:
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
            waiting = self._approvals.for_task(task.id) is not None
            # Retain results in completion order, even for long-running tasks.
            if task.status in _STATUS and not waiting:
                if task.id not in self._finished:
                    self._finished.append(task.id)
            elif task.id in self._finished:
                self._finished.remove(task.id)
            if task.status == "running":
                active.append(task)
                status = "Needs approval" if waiting else "Working"
                working |= status == "Working"
            # Count a new task or status, not every progress update or repaint.
            if item.text(2) != status:
                self._unread_tasks.add(task.id)
                font = item.font(0)
                font.setBold(True)
                item.setFont(0, font)
                item.setText(2, status)
        if len(self._finished) > _FINISHED_LIMIT:
            self._remove_tasks(self._finished[:-_FINISHED_LIMIT])
        self._link.setVisible(bool(active) and (working or len(active) > 1))
        self.tasks_changed.emit()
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

    def _selection(self) -> None:
        self._update_badges()
        item = self.table.currentItem()
        self.detail.setVisible(item is not None)
        if item is None:
            self.detail.clear()
            self.review.hide()
            self.dismiss_task.hide()
            self.stop_task.hide()
            return
        task = item.data(0, Qt.UserRole)
        showing = not self.tasks.isHidden()
        self.review.setVisible(showing and self._approvals.for_task(task.id) is not None)
        self.dismiss_task.setVisible(showing and task.id in self._finished)
        self.stop_task.setVisible(
            showing and isinstance(task, ConversationTask) and task.status == "running"
        )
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
            f"QLabel#eventStatus {{ color: {c['muted']}; min-height: 36px; }}"
            f"QPushButton#readAll {{ color: {c['accent']}; font-size: 12px; padding: 4px; }}"
            f"QPushButton#dismissAll {{ color: {c['accent']};"
            " padding: 2px 6px; font-size: 12px; }"
            f"QPushButton#reviewRequest {{ background: {c['selected']}; color: {c['accent']};"
            " text-align: center; }"
        )
