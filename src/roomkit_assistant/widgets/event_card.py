"""Expanded Activity entry and its actions, shared by all rows of the inbox."""

from __future__ import annotations

from datetime import date, timedelta
from html import escape
from urllib.parse import urlsplit

from PySide6.QtCore import QEvent, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from roomkit_assistant.automations import DEVICE, DOWNLOAD, FOLDER
from roomkit_assistant.event_sources import Observation
from roomkit_assistant.icons import svg_icon
from roomkit_assistant.notifications import Notification
from roomkit_assistant.theme_live import bind_theme
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.reply_text import ReplyText
from roomkit_assistant.widgets.settings.style import settings_colors

KINDS = {
    DEVICE: ("plug", "Network"),
    DOWNLOAD: ("arrow-down-tray", "Download"),
    FOLDER: ("layers", "Folder"),
    "follow_up": ("bell", "Follow-up"),
    "skill_task": ("magnifying-glass", "Scheduled search"),
}


def stamp(event: Observation) -> str:
    when = event.received
    today = date.today()
    if when.date() == today:
        day = "Today"
    elif when.date() == today - timedelta(days=1):
        day = "Yesterday"
    else:
        day = when.strftime("%b %d")
    return f"{day} · {when:%H:%M}"


def _button(label: str, name: str) -> KeyboardButton:
    button = KeyboardButton(label)
    button.setObjectName(name)
    button.setCursor(Qt.PointingHandCursor)
    return button


class EventCard(QFrame):
    resized = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.hide()
        self.entry: Observation | None = None
        self.setObjectName("eventCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 8)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(8)
        self.icon = QLabel()
        self.category = QLabel()
        self.category.setObjectName("eventCategory")
        self.unread = QLabel("Unread")
        self.unread.setObjectName("eventUnread")
        self.time = QLabel()
        self.time.setObjectName("eventTime")
        header.addWidget(self.icon)
        header.addWidget(self.category, 1)
        header.addWidget(self.unread)
        header.addWidget(self.time)
        layout.addLayout(header)

        self.detail = ReplyText("")
        self.detail.setObjectName("eventDetail")
        self.detail.setAccessibleName("Selected event")
        self.detail.setViewportMargins(0, 0, 0, 0)
        self.detail.setTextFormat(Qt.RichText)
        self.detail.anchorClicked.connect(self._open_result)
        layout.addWidget(self.detail)

        self.preview = _button("Show on home", "eventPreview")
        self.preview.setToolTip("Show this alert on the full-screen home")
        self.edit = _button("Edit rule", "eventRule")
        self.ask = _button("Draft question", "eventAsk")
        self.ask.setToolTip("Review the question in chat before sending.")
        self.toggle_read = _button("Mark unread", "eventAction")
        self.dismiss = _button("Dismiss", "eventAction")
        actions = QHBoxLayout()
        actions.addWidget(self.edit, 1)
        actions.addWidget(self.preview, 1)
        layout.addLayout(actions)
        footer = QFrame()
        footer.setObjectName("eventFooter")
        row = QHBoxLayout(footer)
        row.setContentsMargins(0, 6, 0, 0)
        row.setSpacing(2)
        row.addWidget(self.ask)
        row.addStretch()
        row.addWidget(self.toggle_read)
        row.addWidget(self.dismiss)
        layout.addWidget(footer)
        bind_theme(self, self._theme)

    def event(self, event) -> bool:
        handled = super().event(event)
        if event.type() == QEvent.LayoutRequest:
            self.resized.emit()
        return handled

    def display(self, event: Observation | None) -> None:
        self.entry = event
        if not event:
            self.detail.setText("")
            return
        if event.channel == "skill_task":
            briefing = isinstance(event, Notification) and bool(event.briefing)
            self.edit.setText("View schedule" if briefing else "View results")
        else:
            self.edit.setText("View follow-up" if event.watch_id else "Edit rule")
        self.time.setText(stamp(event))
        self._content(settings_colors())

    def _content(self, c: dict[str, str]) -> None:
        event = self.entry
        if not event:
            return
        icon, label = KINDS.get(event.channel, ("clock", "Reminder"))
        if isinstance(event, Notification) and event.briefing:
            icon, label = "sun", "Daily briefing"
        self.icon.setPixmap(svg_icon(icon, c["accent"], 18).pixmap(18, 18))
        self.category.setText(label)
        parts = [
            f'<p style="margin: 0; font-size: 16px; font-weight: 600">{escape(event.title)}</p>'
        ]
        if isinstance(event, Notification) and event.briefing:
            day, _, summary = event.briefing.partition("\n")
            body = escape(summary).replace("\n", "<br>")
            parts.append(f'<p style="margin: 4px 0 0; color: {c["muted"]}">{escape(day)}</p>')
            if body:
                parts.append(f'<p style="margin: 10px 0 0; line-height: 135%">{body}</p>')
            if event.links:
                parts.append(
                    f'<p style="margin: 16px 0 0; color: {c["accent"]}; font-weight: 600">News</p>'
                )
        if isinstance(event, Notification) and (event.links or event.briefing):
            for label, url in event.links:
                host = escape(urlsplit(url).hostname or url)
                caption = escape(label).replace("\n", "<br>")
                parts.append(
                    f'<p style="margin: 12px 0 0">{caption}<br>'
                    f'<a style="color: {c["accent"]}" href="{escape(url)}" '
                    f'title="{escape(url)}">Open on {host} ↗</a></p>'
                )
        elif isinstance(event, Notification) and event.reading:
            parts.extend(
                [
                    '<p style="font-size: 29px; font-weight: 600; margin: 12px 0 0">'
                    f"{escape(event.reading)}</p>",
                    f'<p style="margin: 3px 0; color: {c["muted"]}">{escape(event.source)}</p>',
                    f'<p style="margin: 10px 0 0; color: {c["success"]}">'
                    f"✓  {escape(event.note)}</p>",
                ]
            )
        else:
            detail = escape(event.display_detail).replace("\n", "<br>")
            parts.append(f'<p style="margin: 8px 0 0">{detail}</p>')
            if event.note:
                parts.append(f'<p style="color: {c["muted"]}">{escape(event.note)}</p>')
        if isinstance(event, Notification) and event.delivery:
            parts.append(f'<p style="color: {c["muted"]}">{escape(event.delivery)}</p>')
        self.detail.setText("".join(parts))

    def _open_result(self, url: QUrl) -> None:
        if (
            isinstance(self.entry, Notification)
            and url.isValid()
            and url.scheme() == "https"
            and any(QUrl(link) == url for _, link in self.entry.links)
        ):
            QDesktopServices.openUrl(url)

    def _theme(self) -> None:
        c = settings_colors()
        self.preview.setIcon(svg_icon("layers", c["muted"], 16))
        self.preview.setIconSize(QSize(16, 16))
        self.ask.setIcon(svg_icon("chat-bubble", c["accent"], 16))
        self.setStyleSheet(
            f"QFrame#eventCard {{ background: {c['surface']}; border: 1px solid {c['outline']};"
            "border-radius: 14px; }"
            f"QLabel#eventCategory {{ color: {c['accent']}; font-weight: 600; }}"
            f"QLabel#eventUnread {{ color: {c['accent']}; background: {c['selected']};"
            "border-radius: 7px; padding: 2px 6px; font-size: 11px; font-weight: 600; }"
            f"QLabel#eventTime {{ color: {c['muted']}; }}"
            f"QTextBrowser#eventDetail {{ color: {c['text']}; font-size: 13px; padding: 0;"
            "background: transparent; border: none; }"
            f"QFrame#eventFooter {{ border: none; border-top: 1px solid {c['border']};"
            "background: transparent; }"
            "QPushButton { font-size: 12px; padding: 6px 5px; text-align: center; }"
            f'QPushButton[keyboardFocus="true"] {{ border-color: {c["accent"]}; }}'
            f"QPushButton#eventRule {{ background: {c['selected']}; color: {c['accent']};"
            "font-weight: 600; min-height: 22px; }"
            f"QPushButton#eventPreview {{ border-color: {c['outline']}; color: {c['text']};"
            "min-height: 22px; }"
            f"QPushButton#eventAsk {{ color: {c['accent']}; }}"
            f"QPushButton:hover:enabled {{ background: {c['soft']}; color: {c['text']}; }}"
        )
        self._content(c)
