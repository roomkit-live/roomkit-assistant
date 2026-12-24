"""Activity combines temporary events with locally saved watch notifications."""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import replace
from datetime import date

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.event_sources import Observation
from roomkit_assistant.icons import svg_icon
from roomkit_assistant.notifications import LIMIT, Notification, NotificationHistory
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.event_card import KINDS, EventCard
from roomkit_assistant.widgets.settings.style import settings_colors

logger = logging.getLogger(__name__)
_RETENTION = "Watch alerts stay with their checks. Other events clear when you quit."
_UNREAD = Qt.UserRole + 1


class _EventRow(QStyledItemDelegate):
    """Qt positions one reusable, interactive panel inside the current row."""

    def __init__(self, items: QListWidget, card: EventCard) -> None:
        super().__init__(items)
        self.items = items
        self.card = card
        self.card.resized.connect(self.remeasure)
        self.height = 0

    def remeasure(self) -> None:
        height = self.card.sizeHint().height() + 10
        if height != self.height:
            self.height = height
            self.sizeHintChanged.emit(self.items.currentIndex())

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(
            0,
            self.height if self.items.isPersistentEditorOpen(self.items.item(index.row())) else 72,
        )

    def createEditor(self, parent, option, index):  # noqa: N802
        return self.card

    def eventFilter(self, editor, event) -> bool:  # noqa: N802
        # This row has no edits to commit or cancel. Leave Tab to the buttons
        # and Escape to the surrounding navigation panel.
        if editor is self.card:
            return False
        return super().eventFilter(editor, event)

    def destroyEditor(self, editor, index) -> None:  # noqa: N802
        editor.hide()

    def updateEditorGeometry(self, editor, option, index) -> None:  # noqa: N802
        editor.setGeometry(option.rect.adjusted(1, 1, -1, -9))

    def setEditorData(self, editor, index) -> None:  # noqa: N802
        pass  # The inbox owns the selection and actions.

    def paint(self, painter, option, index) -> None:
        if self.items.isPersistentEditorOpen(self.items.item(index.row())):
            return
        event = index.data(Qt.UserRole)
        c = settings_colors()
        selected = bool(option.state & QStyle.State_Selected)
        rect = option.rect.adjusted(1, 1, -1, -6)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(c["selected"] if selected else c["surface"]))
        painter.setPen(QColor(c["accent"] if selected else c["border"]))
        painter.drawRoundedRect(rect, 9, 9)
        icon = svg_icon(KINDS.get(event.channel, ("clock", ""))[0], c["accent"], 18)
        icon.paint(painter, QRect(rect.x() + 14, rect.y() + 12, 18, 18))
        if index.data(_UNREAD):
            painter.setBrush(QColor(c["accent"]))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(rect.x() + 19, rect.y() + 37, 8, 8)
        title = rect.adjusted(42, 9, -12, -30)
        font = QFont(option.font)
        font.setPixelSize(13)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(c["text"]))
        today = event.received.date() == date.today()
        label = QFontMetrics(font).elidedText(
            event.title, Qt.ElideRight, title.width() - (52 if today else 103)
        )
        painter.drawText(title, Qt.AlignLeft | Qt.AlignVCenter, label)
        font.setWeight(QFont.Normal)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor(c["muted"]))
        painter.drawText(
            title,
            Qt.AlignRight | Qt.AlignVCenter,
            event.received.strftime("%H:%M" if today else "%b %d · %H:%M"),
        )
        detail = title.translated(0, 21)
        line = QFontMetrics(font).elidedText(
            event.display_detail.split("\n", 1)[0], Qt.ElideRight, detail.width()
        )
        painter.drawText(detail, Qt.AlignLeft | Qt.AlignVCenter, line)
        painter.restore()


class EventInbox(QWidget):
    changed = Signal()
    draft_requested = Signal(object)
    preview_requested = Signal(object)
    edit_requested = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.items = QListWidget()
        self.card = EventCard(self.items.viewport())
        self._rows = _EventRow(self.items, self.card)
        self.items.setItemDelegate(self._rows)
        self.items.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.items.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.items.setObjectName("eventList")
        self.items.setAccessibleName("Recent events")
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.items.currentItemChanged.connect(self._selection)
        self._history: NotificationHistory | None = None
        self._unread: set[Observation] = set()

        self.detail = self.card.detail
        self.toggle_read = self.card.toggle_read
        self.ask = self.card.ask
        self.edit = self.card.edit
        self.dismiss = self.card.dismiss
        self.toggle_read.clicked.connect(self._toggle_read)
        self.ask.clicked.connect(self._ask)
        self.edit.clicked.connect(self._edit)
        self.dismiss.clicked.connect(self._dismiss)
        self._cards_enabled = False
        self.from_card: Notification | None = None
        self.card.preview.clicked.connect(self._preview)
        self.status = QLabel()
        self.status.setObjectName("eventStatus")
        self.read_all = KeyboardButton("Mark all read")
        self.read_all.setObjectName("readAll")
        self.read_all.setCursor(Qt.PointingHandCursor)
        self.read_all.clicked.connect(lambda: self._mark(list(self._unread), False))
        actions = QHBoxLayout()
        actions.setContentsMargins(4, 0, 0, 0)
        actions.addWidget(self.status, 1)
        actions.addWidget(self.read_all)
        self.message = QLabel(_RETENTION)
        self.message.setObjectName("subtle")
        self.message.setContentsMargins(4, 10, 4, 4)
        self.message.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 0)
        layout.setSpacing(0)
        layout.addLayout(actions)
        layout.addWidget(self.items, 1)
        layout.addWidget(self.message)

    def set_cards_enabled(self, enabled: bool) -> None:
        self._cards_enabled = enabled
        self._actions()

    def _preview(self) -> None:
        if self._cards_enabled and isinstance(self.card.entry, Notification):
            self.preview_requested.emit(self.card.entry)

    def restore(self, history: NotificationHistory) -> None:
        """Populate the drawer without emitting system notices or starting a task."""
        self._history = history
        try:
            saved = history.recent()
        except (OSError, sqlite3.Error, ValueError, KeyError, StopIteration):
            logger.warning("Could not load watch notifications", exc_info=True)
            return
        for event, unread in reversed(saved):
            self._insert(event, unread)
        self.items.setCurrentRow(0)
        self.select_arrival()
        self.changed.emit()

    def receive(self, event: Observation) -> None:
        self._insert(event, isinstance(event, Notification) or not self.isVisible())
        if self.items.count() > LIMIT:
            self._trim()
        self.changed.emit()

    def _trim(self) -> None:
        """Drop the oldest temporary event, never the one just received or being read.

        With watch alerts alone, the oldest leaves the list and not the store:
        only the user, or the check it belongs to, deletes it.
        """
        events = self._events()
        shown = self.items.currentRow() if self.isVisible() else -1
        old = [row for row in range(len(events) - 1, 0, -1) if row != shown]
        self._drop(next((row for row in old if not isinstance(events[row], Notification)), old[0]))

    def delivery_status(self, event: Notification, status: str) -> None:
        # Delivery text does not affect identity, selection or unread state.
        for row, current in enumerate(self._events()):
            if current == event:
                updated = replace(event, delivery=status)
                self.items.item(row).setData(Qt.UserRole, updated)
                if self.card.entry == event:
                    self.card.display(updated)
                break

    def _insert(self, event: Observation, unread: bool) -> None:
        item = QListWidgetItem(f"{event.received:%H:%M}   {event.title}\n{event.display_detail}")
        item.setData(Qt.UserRole, event)
        item.setData(_UNREAD, unread)
        if unread:
            self._unread.add(event)
        self.items.insertItem(0, item)
        if self.items.currentItem() is None:
            self.items.setCurrentItem(item)
        self._actions()

    def _events(self) -> list[Observation]:
        return [self.items.item(i).data(Qt.UserRole) for i in range(self.items.count())]

    def notifications(self) -> list[Notification]:
        return [e for e in self._events() if isinstance(e, Notification)]

    def is_unread(self, event: Observation) -> bool:
        return event in self._unread

    @property
    def unread_count(self) -> int:
        return len(self._unread)

    def select_arrival(self, event: Notification | None = None) -> None:
        self.from_card = event
        for row, candidate in enumerate(self._events()):
            if candidate == event or (event is None and self.is_unread(candidate)):
                self.items.setCurrentRow(row)
                self.items.scrollToItem(self.items.item(row))
                break
        self._actions()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.visit()

    def visit(self) -> None:
        seen = [e for e in self._unread if not isinstance(e, Notification)]
        if item := self.items.currentItem():
            seen.append(item.data(Qt.UserRole))
        self._mark(seen, False)

    def _save(self, events: list[Observation], unread: bool | None) -> None:
        if self._history is None:
            return
        try:
            self._history.change([e for e in events if isinstance(e, Notification)], unread)
        except (OSError, sqlite3.Error):
            logger.warning("Could not save notification changes", exc_info=True)
            self.message.setText("Changes could not be saved. They apply until you quit.")

    def _toggle_read(self) -> None:
        if item := self.items.currentItem():
            event = item.data(Qt.UserRole)
            self._mark([event], not self.is_unread(event))

    def _mark(self, events: list[Observation], unread: bool) -> None:
        changed = {e for e in events if self.is_unread(e) != unread}
        if not changed:
            return
        self._save(list(changed), unread)
        if unread:
            self._unread.update(changed)
        else:
            self._unread.difference_update(changed)
        for row, event in enumerate(self._events()):
            if event in changed:
                self.items.item(row).setData(_UNREAD, unread)
        self._actions()
        self.changed.emit()

    def _actions(self) -> None:
        item = self.items.currentItem()
        unread = item is not None and self.is_unread(item.data(Qt.UserRole))
        self.card.unread.setVisible(unread)
        self.toggle_read.setText("Mark read" if unread else "Mark unread")
        self.status.setText(f"{self.unread_count} unread" if self._unread else "All read")
        self.read_all.setVisible(bool(self._unread))
        self.card.preview.setVisible(
            self._cards_enabled
            and isinstance(self.card.entry, Notification)
            and self.card.entry != self.from_card
        )

    def dismiss_all(self) -> None:
        self._save(self._events(), None)
        self.items.clear()
        self._unread.clear()
        self._actions()
        self.changed.emit()

    def _take(self, row: int) -> None:
        self._save([self._drop(row)], None)

    def _drop(self, row: int) -> Observation:
        event: Observation = self.items.takeItem(row).data(Qt.UserRole)
        self._unread.discard(event)
        self._actions()
        return event

    def forget(self, room: str) -> None:
        for i in reversed(range(self.items.count())):
            if self.items.item(i).data(Qt.UserRole).room == room:
                self._take(i)
        self.changed.emit()

    def _selection(self, current, previous) -> None:
        if previous is not None:
            self.items.closePersistentEditor(previous)
        event = current.data(Qt.UserRole) if current is not None else None
        self.card.display(event)
        self._actions()
        self.message.setText(_RETENTION)
        if current is not None and event is not None:
            self.items.openPersistentEditor(current)
            self._rows.remeasure()
            self.items.doItemsLayout()
            self.items.scrollToItem(current)
            if self.isVisible():
                self._mark([event], False)

    def _ask(self) -> None:
        if item := self.items.currentItem():
            self.draft_requested.emit(item.data(Qt.UserRole))

    def _edit(self) -> None:
        if item := self.items.currentItem():
            self.edit_requested.emit(item.data(Qt.UserRole))

    def _dismiss(self) -> None:
        if self.items.currentRow() >= 0:
            self._take(self.items.currentRow())
            self.changed.emit()
