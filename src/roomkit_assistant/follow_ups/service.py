"""Schedule approved checks across conversations while the app is open."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from PySide6.QtCore import QObject, Signal

from roomkit_assistant.agent_profiles import CONVERSATION
from roomkit_assistant.desktop_profiles import profile_settings
from roomkit_assistant.follow_ups import stock
from roomkit_assistant.follow_ups.model import FollowUp, Proposal, watch_key
from roomkit_assistant.follow_ups.reading import blocked, read_measurement
from roomkit_assistant.follow_ups.store import FollowUpStore, WatchStorage

logger = logging.getLogger(__name__)


def now() -> datetime:
    return datetime.now(UTC)


def available() -> bool:
    from roomkit_assistant.scheduled_events import available as scheduling

    try:
        from roomkit_tools import WatchTool
    except ImportError:
        return False
    return scheduling() and WatchTool is not None


async def wait_until(when: datetime) -> None:
    from roomkit_tools import Schedule, ScheduleEventSource

    if when > now():
        source = ScheduleEventSource(Schedule(once=when.isoformat()))
        try:
            await anext(source, None)
        finally:
            source.close()


class BoundSource:
    """Never read from a model request or silently switch a saved provider."""

    def __init__(
        self,
        backend: str,
        read: Callable[[Proposal], Awaitable[float | None]],
        approved: Proposal | None,
    ) -> None:
        self.backend = backend
        self._read = read
        self._approved = approved

    def name(self) -> str:
        return self.backend

    async def read(self, resource: str, measure: str, reading_unit: str) -> float | None:
        rule = self._approved
        if rule is None or (rule.resource, rule.measure, rule.reading_unit) != (
            resource,
            measure,
            reading_unit,
        ):
            raise PermissionError("No matching approval")
        return await self._read(rule)


class FollowUps(QObject):
    changed = Signal(str)
    matched = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        store: FollowUpStore,
        read: Callable[[Proposal], Awaitable[float | None]] = read_measurement,
    ) -> None:
        super().__init__()
        self.store = store
        self._read = read
        self._workers: dict[str, asyncio.Task[None]] = {}
        self._slot = asyncio.Semaphore(1)
        self._running = False

    def tool(
        self, backend: str, approved: Proposal | None = None, profile_id: str = CONVERSATION
    ) -> Any:
        from roomkit_tools import WatchTool

        return WatchTool(
            backend=BoundSource(backend, self._read, approved),
            store=WatchStorage(self.store, profile_id),
        )

    def pause_disabled(self) -> None:
        """An explicit opt-out cancels work even if a fetch is in flight."""
        from roomkit_assistant.settings import load_settings

        if not self._running:
            return
        try:
            settings = load_settings()
            for item in self.store.entries():
                scoped = profile_settings(settings, item.profile_id)
                reason = blocked(item.proposal.backend, scoped)
                if item.state == "active" and reason:
                    self._suspend(item, reason)
        except Exception:
            logger.exception("Failed to pause follow-ups")
            self.failed.emit("Could not pause follow-ups. Check Automations.")

    def start(self) -> None:
        if self._running:
            return
        if not available():
            try:
                if self.store.entries():
                    self.failed.emit("Saved follow-ups need a newer version of roomkit-tools.")
            except (OSError, ValueError, sqlite3.Error):
                logger.exception("Could not read saved follow-ups")
            return
        self._running = True
        self.pause_disabled()
        try:
            for item in self.store.entries():
                self._arm(item)
        except Exception:
            logger.exception("Could not restore follow-ups")
            self.failed.emit("Could not restore follow-ups. Check Automations.")

    def _arm(self, item: FollowUp) -> None:
        key = item.watch_id
        if previous := self._workers.pop(key, None):
            previous.cancel()
        if self._running and item.state == "active":
            self._workers[key] = asyncio.ensure_future(self._run(item))

    def _suspend(self, item: FollowUp, reason: str) -> None:
        paused = item.model_copy(update={"state": "paused", "due": None, "problem": reason})
        if self.store.replace(item, paused):
            self._arm(paused)
            self.changed.emit(item.watch_id)

    def approve(self, request: Proposal, profile_id: str = CONVERSATION) -> FollowUp:
        """Only the local approval button calls this. A proposal does not schedule work."""
        # An edited watch keeps its original key. Do not approve stale settings.
        for existing in self.store.entries():
            if existing.profile_id == profile_id and existing.proposal.key == request.key:
                return existing
        self._commit("create", None, request, profile_id)
        item = self.store.get(watch_key(request, profile_id))
        if not item:
            raise RuntimeError("Follow-up was removed")
        return item

    def change(self, item: FollowUp, action: str, proposal: Proposal | None = None) -> None:
        self._commit(action, item, proposal, item.profile_id)

    def _commit(
        self, action: str, before: FollowUp | None, proposal: Proposal | None, profile_id: str
    ) -> None:
        from roomkit_tools import ToolError

        from roomkit_assistant.settings import load_settings

        if not self._running:
            raise RuntimeError("Scheduling unavailable")
        rule = proposal or (before.proposal if before else None)
        if rule is None:
            raise ValueError("Missing follow-up")
        if action not in ("remove", "pause") and blocked(
            rule.backend, profile_settings(load_settings(), profile_id)
        ):
            raise ValueError("Source unavailable")
        key = before.watch_id if before else watch_key(rule, profile_id)
        change = {
            "action": action,
            "watches": [before.snapshot()] if before else [],
            "proposal": proposal.model_dump() if proposal else None,
            "approval_required": True,
        }
        try:
            self.tool(rule.backend, profile_id=profile_id).commit(change, key)
        except ToolError as exc:
            self.changed.emit(key)
            raise ValueError("Refresh this follow-up before retrying") from exc
        if updated := self.store.get(key):
            self._arm(updated)
        elif task := self._workers.pop(key, None):
            task.cancel()
        self.changed.emit(key)

    @staticmethod
    def _denied(item: FollowUp) -> str:
        """Why this agent may no longer read the source. The read checks the app's settings."""
        from roomkit_assistant.settings import load_settings

        if item.profile_id == CONVERSATION:
            return ""
        return blocked(item.proposal.backend, profile_settings(load_settings(), item.profile_id))

    async def _run(self, item: FollowUp) -> None:
        from roomkit_tools import AccessRefusedError

        key = item.watch_id
        try:
            while self._running and item.due is not None:
                await wait_until(min(item.expires, item.due))
                self.changed.emit(key)
                async with self._slot:
                    source = item.proposal
                    if reason := self._denied(item):
                        self._suspend(item, reason)
                        return
                    try:
                        snapshot = await self.tool(source.backend, source, item.profile_id).check(
                            item.snapshot()
                        )
                    except (PermissionError, AccessRefusedError):
                        reason = {
                            "web": "Web fetch disabled",
                            stock.BACKEND: "Check Twelve Data key and exchange access",
                        }.get(source.backend, "Weather unavailable")
                        self._suspend(item, reason)
                        return
                    if not self._running or snapshot is None:
                        return
                    item = FollowUp.from_snapshot(snapshot, item.profile_id)
                self.changed.emit(key)
                if item.state == "matched":
                    self.matched.emit(item)
        except Exception:
            logger.exception("Follow-up worker stopped")
            self.failed.emit("A follow-up stopped. Check Automations.")
        finally:
            if self._workers.get(key) is asyncio.current_task():
                self._workers.pop(key)

    async def stop(self) -> None:
        self._running = False
        tasks = tuple(self._workers.values())
        self._workers.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
