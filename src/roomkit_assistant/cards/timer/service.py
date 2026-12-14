"""Application timers shared by voice, text and the full-screen controls."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from time import time

from PySide6.QtCore import QObject, Signal

from roomkit_assistant.cards.timer import tools
from roomkit_assistant.cards.timer.model import Timer, clock


class TimerService(QObject):
    """Only the desktop rings. Pausing disarms it and resuming rebinds the same public ID."""

    updated = Signal(object)
    removed = Signal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._timers: dict[int, Timer] = {}
        self._lock = asyncio.Lock()

    def _store(self, timer: Timer) -> None:
        self._timers[timer.id] = timer
        self.updated.emit(timer)

    def _select(self, arguments: dict) -> Timer:
        from roomkit import ToolRefusedError

        key = arguments.get("id")
        if arguments.keys() - {"id"} or (key is not None and type(key) is not int):
            raise ToolRefusedError("Expected a timer ID.")
        if key is None and len(self._timers) == 1:
            return next(iter(self._timers.values()))
        if key is None and len(self._timers) > 1:
            raise ToolRefusedError("Several timers exist. Choose one by ID from timer_list.")
        if key not in self._timers:
            raise ToolRefusedError("No such timer. Check timer_list for current timers.")
        return self._timers[key]

    async def call(self, name: str, arguments: dict) -> str:
        from roomkit.tools.context import current_tool_call

        # A spoken instruction and a tap may reach the same alarm in the same frame.
        async with self._lock:
            now = time()
            self._timers = {
                key: timer for key, timer in self._timers.items() if timer.remaining(now)
            }
            if name == "timer_start":
                text, data = await tools.native(name, arguments)
                if data.get("runs_in") == "host" and data.get("id") is not None:
                    key = data["id"]
                    duration = data["seconds"]
                    self._store(
                        Timer(key, duration, data.get("label") or "", key, time() + duration)
                    )
            elif name == "timer_list":
                text, data = await self._list(arguments)
            else:
                timer = self._select(arguments)
                text, data = await self._change(name, timer)
            if call := current_tool_call():
                call.structured_content = {"data": data}
            return text

    async def _list(self, arguments: dict) -> tuple[str, dict]:
        text, data = await tools.native("timer_list", arguments)
        alarms = {item["id"]: item for item in data["timers"]}
        known = {timer.alarm_id: timer for timer in self._timers.values() if not timer.paused}
        now = time()
        for key, item in alarms.items():
            if not item["remaining_seconds"]:
                continue
            if key not in known:
                self._store(
                    Timer(
                        key,
                        item["seconds"],
                        item.get("label") or "",
                        key,
                        now + item["remaining_seconds"],
                    )
                )
            elif abs(known[key].remaining(now) - item["remaining_seconds"]) > 1:
                self._store(replace(known[key], deadline=now + item["remaining_seconds"]))
        for key, timer in known.items():
            if key not in alarms:
                del self._timers[timer.id]
                self.removed.emit(timer.id)
        if not self._timers:
            return text, data
        result = {"timers": [timer.info(now) for timer in self._timers.values()]}
        return json.dumps(result, ensure_ascii=False), result

    async def _change(self, name: str, timer: Timer) -> tuple[str, dict]:
        from roomkit import ToolRefusedError

        if name == "timer_resume":
            if timer.paused_seconds is None:
                raise ToolRefusedError("The timer is already running.")
            seconds = timer.paused_seconds
            _, alarm = await tools.native(
                "timer_start", {"seconds": seconds, "label": timer.label}
            )
            resumed = replace(
                timer, alarm_id=alarm["id"], deadline=time() + seconds, paused_seconds=None
            )
            self._store(resumed)
            return f"Resumed timer {timer.id} for {clock(seconds)}.", resumed.info(time())

        if name == "timer_pause":
            if timer.paused:
                raise ToolRefusedError("The timer is already paused.")
            _, result = await tools.native("timer_cancel", {"id": timer.alarm_id})
            left = result["cancelled"]["remaining_seconds"]
            if not left:
                raise ToolRefusedError("The timer has ended.")
            paused = replace(timer, alarm_id=None, paused_seconds=left)
            self._store(paused)
            return f"Paused timer {timer.id} with {clock(left)} left.", paused.info(time())

        if name != "timer_cancel":
            raise ToolRefusedError("Unknown timer control.")
        if not timer.paused:
            await tools.native("timer_cancel", {"id": timer.alarm_id})
        del self._timers[timer.id]
        self.removed.emit(timer.id)
        return f"Cancelled timer {timer.id}.", {"cancelled": timer.info(time())}
