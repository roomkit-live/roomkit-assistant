"""Bind a validated snapshot to a stable view, with a local inactivity deadline."""

from __future__ import annotations

from time import monotonic

from PySide6.QtCore import QObject, QTimer

from roomkit_assistant.cards.agenda.view import AgendaButton
from roomkit_assistant.cards.answer.view import AnswerButton
from roomkit_assistant.cards.carousel import CardCarousel
from roomkit_assistant.cards.checklist.view import ChecklistButton
from roomkit_assistant.cards.gallery.model import Gallery
from roomkit_assistant.cards.gallery.view import GalleryButton
from roomkit_assistant.cards.home.view import HomeButton
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.cards.recipe.view import RecipeButton
from roomkit_assistant.cards.reminders.view import RemindersButton
from roomkit_assistant.cards.route.view import RouteButton
from roomkit_assistant.cards.schema import Snapshot
from roomkit_assistant.cards.search.view import SearchButton
from roomkit_assistant.cards.weather.view import WeatherButton
from roomkit_assistant.cards.world_clock.view import ClockButton

VIEWS: dict[str, type[Panel]] = {
    "weather": WeatherButton,
    "world_clock": ClockButton,
    "agenda": AgendaButton,
    "reminders": RemindersButton,
    "home": HomeButton,
    "checklist": ChecklistButton,
    "recipe": RecipeButton,
    "route": RouteButton,
    "search": SearchButton,
    "answer": AnswerButton,
    Gallery.id: GalleryButton,
}


class Snapshots(QObject):
    def __init__(self, carousel: CardCarousel) -> None:
        super().__init__(carousel)
        self._carousel = carousel
        self._views: dict[str, Panel] = {}
        self._deadlines: dict[str, float] = {}
        # Home's clock stops in compact mode. Stale cards must still disappear.
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.expire)

    def show(self, data: Snapshot | Gallery) -> None:
        key = data.id
        view = self._views.get(key)
        if view is None:
            view = VIEWS[key](self._carousel)
            view.dismissed.connect(lambda: self.remove(key))
            view.interacted.connect(lambda: self._renew(key))
            self._views[key] = view
            view.display(data)
            self._carousel.add(f"card:{key}", view, select=True)
        else:
            view.display(data)
            self._carousel.reveal(f"card:{key}")
        self._renew(key)
        if not self._timer.isActive():
            self._timer.start()

    def _renew(self, key: str) -> None:
        self._deadlines[key] = monotonic() + self._views[key].lifetime

    def remove(self, key: str) -> None:
        del self._views[key]
        del self._deadlines[key]
        self._carousel.remove(f"card:{key}")
        if not self._views:
            self._timer.stop()

    def clear(self, *, private_only: bool = False) -> None:
        for key, view in list(self._views.items()):
            if not private_only or view.private:
                self.remove(key)

    def expire(self) -> None:
        now = monotonic()
        for key, deadline in list(self._deadlines.items()):
            if now >= deadline:
                self.remove(key)
            elif self._views[key].isVisible():
                self._views[key].tick()
