"""Keep Activity previews and approvals in sync without tying them to a Live session."""

from __future__ import annotations

from time import monotonic
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

from roomkit_assistant.cards.carousel import CardCarousel
from roomkit_assistant.cards.task.model import TaskCard, task_cards
from roomkit_assistant.cards.task.view import TaskButton

if TYPE_CHECKING:
    from roomkit_assistant.acp_agents import ACPPermission, ACPTask
    from roomkit_assistant.conversation_tasks import ConversationTask

_RESULT_SECONDS = 30


class TaskCards(QObject):
    details = Signal(str)
    review = Signal(object)
    chat = Signal()
    stop = Signal(str)
    counts_changed = Signal(int, int)

    def __init__(self, carousel: CardCarousel) -> None:
        super().__init__(carousel)
        self._carousel = carousel
        self._buttons: dict[str, TaskButton] = {}
        self._tasks: list[TaskCard] = []
        self._expires: dict[str, float] = {}

    def counts(self) -> tuple[int, int]:
        states = [card.status for card in self._tasks]
        return states.count("running"), states.count("waiting")

    def set_tasks(
        self,
        tasks: list[ACPTask | ConversationTask],
        requests: list[ACPPermission],
        updates: dict[str, dict],
    ) -> None:
        cards = task_cards(tasks, requests, updates)
        now = monotonic()
        # Keep deadlines for expired/hidden results as long as Activity retains
        # them. An unrelated progress update must not bring them back.
        deadlines = {}
        for card in cards:
            if card.finished:
                age = updates[card.id]["last_update_seconds_ago"] if card.live else 0
                deadlines[card.id] = self._expires.get(card.id, now + _RESULT_SECONDS - age)
        self._expires = deadlines
        active = [c for c in cards if not c.finished or self._expires[c.id] > now]
        if active != self._tasks:
            self._tasks = active
            self._sync()

    def expire(self) -> None:
        now = monotonic()
        remaining = [c for c in self._tasks if self._expires.get(c.id, now + 1) > now]
        if len(remaining) != len(self._tasks):
            self._tasks = remaining
            self._sync()

    def _sync(self) -> None:
        active = {card.id for card in self._tasks}
        for key in self._buttons.keys() - active:
            self._buttons.pop(key)
            self._carousel.remove(key)
        for card in self._tasks:
            button = self._buttons.get(card.id)
            if button is None:
                button = TaskButton(self._carousel)
                button.activated.connect(lambda b=button: self._open(b))
                button.action.clicked.connect(lambda _=False, b=button: self._action(b))
                self._buttons[card.id] = button
                button.set_card(card)
                self._carousel.add(card.id, button, select=button.priority)
            elif button.card != card:
                button.set_card(card)
        self.counts_changed.emit(*self.counts())

    def _open(self, button: TaskButton) -> None:
        card = button.card
        if card.request:
            self.review.emit(card.request)
        elif card.live:
            self.chat.emit()
        else:
            self.details.emit(card.id)

    def _action(self, button: TaskButton) -> None:
        card = button.card
        if not button.current:
            return
        if card.can_stop:
            self.stop.emit(card.id)
        elif card.finished:
            self._expires[card.id] = 0
            self.expire()
