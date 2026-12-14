"""Keep one card per timer, including paused timers, after the session ends."""

from __future__ import annotations

import asyncio
from time import time

from PySide6.QtCore import QObject, QTimer

from roomkit_assistant.cards.carousel import CardCarousel
from roomkit_assistant.cards.timer.model import Timer
from roomkit_assistant.cards.timer.service import TimerService
from roomkit_assistant.cards.timer.tools import enabled
from roomkit_assistant.cards.timer.view import TimerButton

_FINISHED_SECONDS = 30


class TimerCards(QObject):
    def __init__(self, carousel: CardCarousel, service: TimerService) -> None:
        super().__init__(carousel)
        self._carousel = carousel
        self._service = service
        self._off: frozenset[str] = frozenset()
        self._buttons: dict[int, TimerButton] = {}
        self._pending: dict[int, asyncio.Task] = {}
        self._errors: dict[int, str] = {}
        self._tick = QTimer(self)
        self._tick.setInterval(250)
        self._tick.timeout.connect(self.refresh)
        service.updated.connect(self._show)
        service.removed.connect(self._remove)

    def configure(self, off: frozenset[str]) -> None:
        self._off = off
        for key, button in list(self._buttons.items()):
            if "show_card" in off:
                self._remove(key)
            else:
                self._display(button, button.timer)

    def _show(self, timer: Timer) -> None:
        if "show_card" in self._off:
            return
        self._errors.pop(timer.id, None)
        button = self._buttons.get(timer.id)
        if button is None:
            button = TimerButton(self._carousel)
            button.command.connect(lambda action, key=timer.id: self._command(key, action))
            self._buttons[timer.id] = button
            self._display(button, timer)
            self._carousel.add(f"timer:{timer.id}", button, select=True)
        else:
            self._display(button, timer)
        self._schedule()

    def _display(self, button: TimerButton, timer: Timer) -> None:
        toggle = "timer_resume" if timer.paused else "timer_pause"
        button.display(
            timer,
            timer.remaining(time()),
            can_toggle=enabled(toggle, self._off),
            can_cancel=enabled("timer_cancel", self._off),
            busy=timer.id in self._pending,
            error=self._errors.get(timer.id, ""),
        )

    def _remove(self, key: int) -> None:
        if self._buttons.pop(key, None) is not None:
            self._carousel.remove(f"timer:{key}")
            self._errors.pop(key, None)
            self._schedule()

    def _schedule(self) -> None:
        if not any(not b.timer.paused for b in self._buttons.values()):
            self._tick.stop()
        elif not self._tick.isActive():
            self._tick.start()

    def refresh(self) -> None:
        now = time()
        for key, button in list(self._buttons.items()):
            timer = button.timer
            if not timer.paused and now >= timer.deadline + _FINISHED_SECONDS:
                self._remove(key)
            elif timer.remaining(now) != button.seconds:
                self._display(button, timer)

    def _command(self, key: int, action: str) -> None:
        if key in self._pending or key not in self._buttons:
            return
        if action == "dismiss":
            self._remove(key)
            return
        if not enabled(action, self._off):
            return
        self._errors.pop(key, None)
        self._pending[key] = asyncio.create_task(self._run(key, action))
        button = self._buttons[key]
        self._display(button, button.timer)

    async def _run(self, key: int, action: str) -> None:
        try:
            await self._service.call(action, {"id": key})
        except Exception:
            self._errors[key] = "Try again"
        finally:
            self._pending.pop(key, None)
            if button := self._buttons.get(key):
                self._display(button, button.timer)

    async def shutdown(self) -> None:
        self._tick.stop()
        if self._pending:
            await asyncio.gather(*self._pending.values(), return_exceptions=True)
