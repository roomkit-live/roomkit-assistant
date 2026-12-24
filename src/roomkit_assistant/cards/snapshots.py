"""Bind a validated snapshot to a stable view, with a local inactivity deadline."""

from __future__ import annotations

from time import monotonic

from PySide6.QtCore import QObject, QTimer, Signal

from roomkit_assistant.cards.agenda.view import AgendaButton
from roomkit_assistant.cards.answer.view import AnswerButton
from roomkit_assistant.cards.capture.model import Capture
from roomkit_assistant.cards.capture.view import CaptureButton
from roomkit_assistant.cards.carousel import CardCarousel
from roomkit_assistant.cards.checklist.view import ChecklistButton
from roomkit_assistant.cards.follow_up.view import FollowUpButton
from roomkit_assistant.cards.gallery.model import Gallery
from roomkit_assistant.cards.gallery.view import GalleryButton
from roomkit_assistant.cards.home.reading import HomeReading, HomeTap
from roomkit_assistant.cards.home.view import HomeButton
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.cards.recipe.model import ManagedRecipe
from roomkit_assistant.cards.recipe.view import RecipeButton
from roomkit_assistant.cards.reminders.view import RemindersButton
from roomkit_assistant.cards.route.view import RouteButton
from roomkit_assistant.cards.schema import Snapshot
from roomkit_assistant.cards.search.results import WebSources
from roomkit_assistant.cards.search.view import SearchButton
from roomkit_assistant.cards.skill_task.view import TaskButton
from roomkit_assistant.cards.tools import CardCommand
from roomkit_assistant.cards.weather.view import WeatherButton
from roomkit_assistant.cards.world_clock.view import ClockButton
from roomkit_assistant.follow_ups.service import FollowUps
from roomkit_assistant.skill_tasks.service import SkillTasks

VIEWS: dict[str, type[Panel]] = {
    "follow_up": FollowUpButton,
    "skill_task": TaskButton,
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
    Capture.id: CaptureButton,
}


class Snapshots(QObject):
    checklist_toggled = Signal(str)
    home_tapped = Signal(object)
    photo_requested = Signal(object)
    follow_up_reviewed = Signal(object, str)
    search_reviewed = Signal(object, str, object)

    def __init__(
        self,
        carousel: CardCarousel,
        follow_ups: FollowUps | None = None,
        skill_tasks: SkillTasks | None = None,
    ) -> None:
        super().__init__(carousel)
        self._carousel = carousel
        self._follow_ups = follow_ups
        self._skill_tasks = skill_tasks
        self._views: dict[str, Panel] = {}
        self._deadlines: dict[str, float] = {}
        # Home's clock stops in compact mode. Stale cards must still disappear.
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.expire)

    def show(self, data: Snapshot | Gallery) -> None:
        key = data.id
        view = self._views.get(key)
        if isinstance(data, WebSources) and data.continuation:
            # Later batches leave the reader's page, selection and dismissal intact.
            if isinstance(view, SearchButton) and isinstance(view.data, WebSources):
                view.data = data
                view.present(view.current)
                if f"card:{key}" in self._carousel.cards:
                    self._renew(key)
            return
        if view is None:
            view = VIEWS[key](self._carousel)
            if isinstance(view, FollowUpButton) and self._follow_ups is not None:
                view.bind(self._follow_ups)
                view.reviewed.connect(self.follow_up_reviewed)
            if isinstance(view, TaskButton):
                view.manager = self._skill_tasks
                view.reviewed.connect(self.search_reviewed)
            if isinstance(view, CaptureButton):
                view.requested.connect(self.photo_requested)
            if isinstance(view, ChecklistButton):
                view.toggled.connect(self.checklist_toggled)
            if isinstance(view, HomeButton):
                view.command.connect(self.home_tapped)
            view.dismissed.connect(lambda: self._dismiss(key))
            view.interacted.connect(lambda: self._renew(key))
            self._views[key] = view
            view.display(data)
            self._carousel.add(f"card:{key}", view, select=True)
        else:
            view.display(data)
            self._reveal(key, center=isinstance(data, (WebSources, Capture)))
        self._renew(key)
        if not self._timer.isActive():
            self._timer.start()

    def review_follow_up(self, key: str = "follow_up") -> None:
        view = self._views.get(key)
        if isinstance(view, (FollowUpButton, TaskButton)):
            view.review()

    def capture(self, previous: Capture) -> CaptureButton | None:
        view = self._views.get(Capture.id)
        return view if isinstance(view, CaptureButton) and view.data is previous else None

    def home_finished(self, tap: HomeTap, observed: HomeReading | None) -> None:
        view = self._views.get("home")
        if isinstance(view, HomeButton):
            view.finished(tap, observed)

    def _dismiss(self, key: str) -> None:
        # Image previews cannot be reopened by the model. Release them immediately.
        if key in (Gallery.id, Capture.id):
            self.remove(key)
        else:
            self._carousel.remove(f"card:{key}", keep=True)

    def _reveal(self, key: str, *, center: bool) -> None:
        slot = f"card:{key}"
        if slot in self._carousel.cards:
            self._carousel.reveal(slot, center=center)
        else:
            self._carousel.attach(slot, self._views[key])

    def control(self, command: CardCommand) -> dict:
        """Report display state. Recipe data is private to the internal read command."""
        key = command.kind
        slot = f"card:{key}"
        reveal = command.action == "reopen"
        if self._expired(key):
            self.remove(key)
        view = self._views.get(key)
        if view is None:
            if reveal:
                raise ValueError("No saved card in this conversation. Ask for the missing data.")
            return {"id": key, "display": "missing", "visible": False}

        result: dict = {"id": key}
        if reveal:
            self._reveal(key, center=True)
            self._renew(key)

        result.update(
            display=self._carousel.display_state(slot),
            visible=view.isVisible(),
            page=view.page + 1,
            pages=view.pages(),
        )
        if isinstance(view, ChecklistButton):
            result.update(item_count=len(view.data.items), checked_count=len(view.checked))
            if command.action == "status":
                result["items"] = view.item_status()
        if isinstance(view, FollowUpButton):
            result["follow_up"] = view.state
        if command.action == "read" and isinstance(view.data, ManagedRecipe):
            result["recipe"] = view.data.model_dump(exclude={"source"})
        return result

    def _renew(self, key: str) -> None:
        self._deadlines[key] = monotonic() + self._views[key].lifetime

    def discard(self, key: str) -> None:
        if key in self._views:
            self.remove(key)

    def remove(self, key: str) -> None:
        view = self._views.pop(key)
        if isinstance(view, (FollowUpButton, TaskButton)):
            view.close_review()
        del self._deadlines[key]
        if f"card:{key}" in self._carousel.cards:
            self._carousel.remove(f"card:{key}")
        else:
            view.deleteLater()
        if not self._views:
            self._timer.stop()

    def clear(self, *, private_only: bool = False) -> None:
        for key, view in list(self._views.items()):
            if not private_only or view.private:
                self.remove(key)

    def _expired(self, key: str) -> bool:
        """Past its time, unless its review is open: closing that would drop the answer."""
        if key not in self._deadlines or monotonic() < self._deadlines[key]:
            return False
        view = self._views[key]
        return not (isinstance(view, (FollowUpButton, TaskButton)) and view.dialog)

    def expire(self) -> None:
        for key in list(self._deadlines):
            if self._expired(key):
                self.remove(key)
            elif self._views[key].isVisible():
                self._views[key].tick()
