"""A session-only inbox. A new arrival never replaces the selected event."""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QTextOption
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from roomkit_assistant.automations import DEVICE, DOWNLOAD, FOLDER
from roomkit_assistant.event_sources import Observation
from roomkit_assistant.icons import svg_icon
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.settings.style import settings_colors

_LIMIT = 100
_RETENTION = f"The last {_LIMIT} events stay here until you quit."
_ICONS = {
    DEVICE: "plug",
    DOWNLOAD: "arrow-down-tray",
    FOLDER: "layers",
    "follow_up": "bell",
    "skill_task": "bell",
}


class _EventRow(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(0, 67)

    def paint(self, painter, option, index) -> None:
        event = index.data(Qt.UserRole)
        c = settings_colors()
        selected = bool(option.state & QStyle.State_Selected)
        rect = option.rect.adjusted(1, 1, -1, -6)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(c["selected"] if selected else c["surface"]))
        painter.setPen(QColor(c["accent"] if selected else c["border"]))
        painter.drawRoundedRect(rect, 9, 9)
        icon = svg_icon(_ICONS.get(event.channel, "bolt"), c["accent"], 18)
        icon.paint(painter, QRect(rect.x() + 14, rect.y() + 12, 18, 18))
        title = rect.adjusted(42, 9, -12, -30)
        font = QFont(option.font)
        font.setPixelSize(13)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(c["text"]))
        label = QFontMetrics(font).elidedText(event.title, Qt.ElideRight, title.width() - 50)
        painter.drawText(title, Qt.AlignLeft | Qt.AlignVCenter, label)
        font.setWeight(QFont.Normal)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor(c["muted"]))
        painter.drawText(title, Qt.AlignRight | Qt.AlignVCenter, event.received.strftime("%H:%M"))
        detail = title.translated(0, 21)
        line = QFontMetrics(font).elidedText(event.display_detail, Qt.ElideRight, detail.width())
        painter.drawText(detail, Qt.AlignLeft | Qt.AlignVCenter, line)
        painter.restore()


class EventInbox(QWidget):
    changed = Signal()
    draft_requested = Signal(object)
    edit_requested = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.items = QListWidget()
        self.items.setItemDelegate(_EventRow(self.items))
        self.items.setObjectName("eventList")
        self.items.setAccessibleName("Recent events")
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.items.currentRowChanged.connect(self._selection)
        self._unread: set[Observation] = set()

        self.detail = QPlainTextEdit()
        self.detail.setObjectName("eventDetail")
        self.detail.setAccessibleName("Selected event")
        self.detail.setReadOnly(True)
        self.detail.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.detail.setFixedHeight(84)
        self.message = QLabel(_RETENTION)
        self.message.setObjectName("subtle")
        self.message.setContentsMargins(8, 10, 8, 4)
        self.message.setWordWrap(True)
        self.ask = KeyboardButton("Draft question")
        self.ask.setObjectName("primaryAction")
        self.ask.setToolTip(
            "Review a draft in the linked conversation or current chat before sending."
        )
        self.edit = KeyboardButton("Edit rule")
        self.dismiss = KeyboardButton("Dismiss")
        self.ask.clicked.connect(self._ask)
        self.edit.clicked.connect(self._edit)
        self.dismiss.clicked.connect(self._dismiss)
        row = QHBoxLayout()
        row.setSpacing(4)
        for action in (self.ask, self.edit, self.dismiss):
            action.setCursor(Qt.PointingHandCursor)
            row.addWidget(action)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 0)
        layout.setSpacing(0)
        layout.addWidget(self.items, 1)
        layout.addWidget(self.detail)
        layout.addLayout(row)
        layout.addWidget(self.message)

    def receive(self, event: Observation) -> None:
        current = self.items.currentItem()
        item = QListWidgetItem(f"{event.received:%H:%M}   {event.title}\n{event.display_detail}")
        item.setData(Qt.UserRole, event)
        self.items.insertItem(0, item)
        if not self.isVisible():
            self._unread.add(event)
        if self.items.count() > _LIMIT:
            self._take(_LIMIT)
        if current is None or self.items.currentRow() < 0:
            self.items.setCurrentItem(item)
        self.changed.emit()

    @property
    def unread_count(self) -> int:
        return len(self._unread)

    def mark_read(self) -> None:
        self._unread.clear()

    def dismiss_all(self) -> None:
        self.items.clear()
        self._unread.clear()
        self.changed.emit()

    def _take(self, row: int) -> None:
        item = self.items.takeItem(row)
        self._unread.discard(item.data(Qt.UserRole))

    def forget(self, room: str) -> None:
        for i in reversed(range(self.items.count())):
            if self.items.item(i).data(Qt.UserRole).room == room:
                self._take(i)
        self.changed.emit()

    def _selection(self) -> None:
        if item := self.items.currentItem():
            event = item.data(Qt.UserRole)
            self.edit.setText(
                "View listings"
                if event.channel == "skill_task"
                else "View follow-up"
                if event.watch_id
                else "Edit rule"
            )
            self.detail.setPlainText(
                f"{event.received:%a, %b %d · %H:%M}  ·  {event.title}\n{event.display_detail}"
                + (f"\n{event.note}" if event.note else "")
            )
            self.message.setText(_RETENTION)
        else:
            self.detail.clear()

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
