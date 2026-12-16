"""One carousel slot for delivered alerts. Opening a page selects its exact inbox row."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal

from roomkit_assistant.cards.carousel import CardCarousel
from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.notifications import Notification

if TYPE_CHECKING:
    from roomkit_assistant.widgets.event_inbox import EventInbox


class NotificationCard(Panel):
    opened = Signal(object)
    header_icon = "bell"
    tint = "#38476a"
    color = "#c6d7ff"
    data: list[Notification]

    def __init__(self, parent: CardCarousel, unread: Callable[[Notification], bool]) -> None:
        super().__init__(parent)
        self.unread = unread
        self.dismiss.setToolTip("Hide card and keep alerts in Activity")

    @property
    def alert(self) -> Notification:
        return self.data[self.page]

    def pages(self) -> int:
        return len(self.data)

    def heading(self) -> str:
        count = sum(map(self.unread, self.data))
        return f"Alerts · {count} new" if count else "Watch alerts"

    def summary(self) -> str:
        return f"{self.alert.title}. {self.alert.detail}. Open in Activity"

    def present(self, current: bool) -> None:
        super().present(current)
        self.setCursor(Qt.PointingHandCursor)

    def activate(self) -> None:
        if self.current:
            self.opened.emit(self.alert)

    def draw(self, c: Canvas) -> None:
        event = self.alert
        new = self.unread(event)
        stamp = event.received.strftime("%b %d · %H:%M")
        if event.briefing:
            kind = "Daily briefing"
            body = event.briefing.partition("\n")[2]
            if event.links:
                n = len(event.links)
                kind += f" · {n} {'article' if n == 1 else 'articles'}"
                body = body or event.links[0][0]
        elif event.links:
            n = len(event.links)
            kind = f"{n} new {'match' if n == 1 else 'matches'}"
            body = "\n".join(label for label, _url in event.links[:2])
        else:
            kind = "Condition met"
            body = event.detail
        c.text(kind, 0.06, 0.32, 0.47, 0.9, MUTED)
        c.text(stamp, 0.54, 0.32, 0.40, 0.85, MUTED, align=Qt.AlignRight)
        if event.reading:
            c.text(event.title, 0.06, 0.45, 0.88, 1.0, bold=True)
            c.text(event.reading, 0.06, 0.59, 0.88, 1.58, bold=True)
            c.text(event.source, 0.06, 0.72, 0.88, 0.87, MUTED)
        else:
            c.text(event.title, 0.06, 0.48, 0.88, 1.24, bold=True)
            c.paragraph(body, 0.55, 0.77, 1.0)
        c.rule(0.80)
        c.text("View details  ›", 0.06, 0.90, 0.62, 0.95, self.color, bold=True)
        c.text(
            "Unread" if new else "Read",
            0.68,
            0.90,
            0.26,
            0.85,
            "#ffcf9d" if new else MUTED,
            align=Qt.AlignRight,
        )


class NotificationCards:
    key = "watch-alerts"

    def __init__(self, carousel: CardCarousel, inbox: EventInbox) -> None:
        self.carousel = carousel
        self.inbox = inbox
        self.card = NotificationCard(carousel, inbox.is_unread)
        self.card.hide()
        self.card.dismissed.connect(self.hide)
        self._wired = False
        self._enabled = True
        self._unread: set[Notification] = set()
        inbox.changed.connect(self.refresh)

    def enable(self, enabled: bool) -> None:
        if self._enabled == enabled:
            return
        self._enabled = enabled
        self._unread.clear()
        self.refresh()

    def hide(self) -> None:
        if self.key in self.carousel.cards:
            self.carousel.remove(self.key, keep=True)
            self.card.data = []

    def refresh(self) -> None:
        events = self.inbox.notifications() if self._enabled else []
        unread = {e for e in events if self.inbox.is_unread(e)}
        fresh = unread - self._unread
        if self.key in self.carousel.cards and set(self.card.data).issubset(events):
            if unread == self._unread:
                return
            # Reading an alert through its card should not move the carousel.
            if not fresh and self.card.alert == self.inbox.from_card:
                self._unread = unread
                self.card.present(self.card.current)
                return
        self._unread = unread
        if fresh:
            self.show(events, next(e for e in events if e in fresh))
        elif not unread:
            self.hide()
        elif self.key in self.carousel.cards:
            selected = self.card.alert
            if selected not in unread:
                selected = next(e for e in events if e in unread)
            self.show(events, selected)

    def show(
        self, events: list[Notification], selected: Notification, *, center: bool = False
    ) -> None:
        if not self._enabled or not events:
            return
        card = self.card
        card.data = events
        card.page = events.index(selected) if selected in events else 0
        if not self._wired:
            self._wired = True
            self.carousel.add(self.key, card, select=center)
        elif self.key not in self.carousel.cards:
            self.carousel.attach(self.key, card, select=center)
        else:
            card.present(card.current)
            if center:
                self.carousel.reveal(self.key, center=True)
