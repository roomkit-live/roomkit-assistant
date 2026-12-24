"""Run locally approved skill tasks outside conversation lifetimes."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from PySide6.QtCore import QLockFile, QObject, Signal

from roomkit_assistant.account_review import Approval
from roomkit_assistant.agent_profiles import CONVERSATION
from roomkit_assistant.desktop_profiles import profile_settings
from roomkit_assistant.follow_ups.service import wait_until
from roomkit_assistant.notifications import Notification
from roomkit_assistant.settings import load_settings
from roomkit_assistant.skill_tasks import briefing, custom, runner
from roomkit_assistant.skill_tasks.model import (
    Grants,
    TaskReview,
    criteria,
    grants,
    permits,
)
from roomkit_assistant.skill_tasks.search import Search
from roomkit_assistant.skill_tasks.sources import Scan
from roomkit_assistant.skill_tasks.store import ProfileStore, Row, TaskStore
from roomkit_assistant.skill_tasks.web import scan
from roomkit_assistant.tool_catalog import disabled_tools

logger = logging.getLogger(__name__)
type Reader = Callable[[Search, dict], Awaitable[Scan]]
# Another process can hold the database, or a schedule's lock, for a while.
_RETRY_SECONDS = 5.0
_RETRY_LIMIT_SECONDS = 600.0


async def run_skill(filters: Search, settings: dict) -> Scan:
    if isinstance(filters, briefing.Criteria):
        return await briefing.prepare(filters, settings)
    return await scan(filters, settings)


def available() -> bool:
    try:
        from roomkit_tools import AutomationTool, ScheduleEventSource
    except ImportError:
        return False
    return AutomationTool is not None and ScheduleEventSource is not None


def local_change(row: Row, action: str) -> Row:
    """Use the same revision check for a local button as a reviewed proposal."""
    return {
        "action": action,
        "approval_required": True,
        "proposal": None,
        "automations": [{k: v for k, v in row.items() if k != "history"}],
    }


class SkillTasks(QObject):
    changed = Signal()
    digest = Signal(object)
    failed = Signal(str)
    approval_requested = Signal(object)

    def __init__(self, store: TaskStore, reader: Reader = run_skill) -> None:
        super().__init__()
        self.store = store
        self.reader = reader
        self._workers: dict[str, asyncio.Task[None]] = {}
        self._slot = asyncio.Semaphore(1)
        self._running = False
        self._restoring: asyncio.TimerHandle | None = None
        self._unreadable: frozenset[str] = frozenset()

    def tool(
        self, profile_id: str = CONVERSATION, skills: dict[str, list[str]] | None = None
    ) -> Any:
        from roomkit_tools import AutomationTool

        if skills is None:
            skills = grants(profile_settings(load_settings(), profile_id))
        return AutomationTool(skills=skills, store=ProfileStore(self.store, profile_id))

    def _ask(self, approval: Approval) -> None:
        approval.background = True
        self.approval_requested.emit(approval)

    def start(self) -> None:
        if self._running or not available():
            return
        self._running = True
        self.settings_changed()

    def settings_changed(self) -> None:
        if not self._running:
            return
        self._cancel_restore()
        faults = 0
        try:
            settings = load_settings()
            permissions: dict[str, Grants] = {}
            for profile_id, row in self.store.schedules():
                try:
                    if profile_id not in permissions:
                        permissions[profile_id] = grants(profile_settings(settings, profile_id))
                    self._apply(row, profile_id, permissions[profile_id])
                except (sqlite3.Error, OSError):
                    raise
                except Exception:
                    # One schedule must not keep the others from running.
                    logger.exception("Could not restore a scheduled skill")
                    faults += 1
        except (sqlite3.Error, OSError) as exc:
            logger.warning("Could not read scheduled skills (%s)", type(exc).__name__)
            self._restoring = asyncio.get_event_loop().call_later(
                _RETRY_SECONDS, self.settings_changed
            )
            return
        except Exception:
            logger.exception("Could not restore scheduled skills")
            faults += 1
        unreadable = self.store.unreadable
        if faults or unreadable - self._unreadable:
            self.failed.emit("Could not restore a scheduled skill. Check Automations.")
        self._unreadable = unreadable

    def _apply(self, row: Row, profile_id: str, allowed: Grants) -> None:
        """Arm a schedule its agent may still run. Pause the others."""
        key = row["automation_id"]
        if not permits(row["proposal"], allowed):
            if worker := self._workers.get(key):
                worker.cancel()
                # An in-progress check records its cancellation and pauses itself.
                if row["state"] == "running":
                    return
            if row["state"] == "active":
                self.commit(TaskReview(key=key, change=local_change(row, "pause")))
                return
        if key not in self._workers:
            self._arm(row, profile_id)

    def _cancel_restore(self) -> None:
        if self._restoring is not None:
            self._restoring.cancel()
            self._restoring = None

    def _arm(self, row: Row, profile_id: str, report: asyncio.Future[Row] | None = None) -> None:
        if self._running and row["state"] in ("active", "running"):
            key = row["automation_id"]
            worker = asyncio.ensure_future(self._work(row, profile_id, report))
            self._workers[key] = worker
            if report is not None:
                # Also release a waiting conversation if cancelled before the worker starts.
                worker.add_done_callback(lambda _: report.cancel())

    def commit(self, review: TaskReview) -> asyncio.Future[Row] | None:
        """Return a receipt for this immediate check, independent of later daily runs."""
        from roomkit_tools import ToolError

        if not self._running:
            raise RuntimeError("Scheduling unavailable")
        key = review.key
        if review.action == "create":
            if not review.profile_id:
                raise ValueError("Missing agent for this schedule")
            profile_id = review.profile_id
        else:
            profile_id = self.store.owner(key)
            if review.profile_id is not None and review.profile_id != profile_id:
                raise ValueError("This schedule belongs to another agent")
        scoped = profile_settings(load_settings(), profile_id)
        allowed = grants(scoped)
        if review.profile_id is not None and "show_card" in disabled_tools(scoped):
            raise ValueError("Enable Assistant cards to review changes")
        # Local controls can still stop or remove a revoked schedule.
        if review.profile_id is not None or review.action not in ("pause", "remove"):
            if not permits(review.rule, allowed):
                raise ValueError("Enable the skill and its requested tools")
            criteria(review.rule)
        if review.action == "create" and any(
            item["proposal"] == review.rule for item in self.store.entries(profile_id)
        ):
            raise ValueError("This search already exists")
        try:
            row = self.tool(profile_id, allowed).commit(review.change, key)
        except ToolError as exc:
            raise ValueError("Task changed during review") from exc
        if old := self._workers.pop(key, None):
            old.cancel()
        report: asyncio.Future[Row] | None = None
        if row:
            if review.action in ("create", "run_now"):
                report = asyncio.get_event_loop().create_future()
            self._arm(row, profile_id, report)
        self.changed.emit()
        return report

    async def _work(self, row: Row, profile_id: str, report: asyncio.Future[Row] | None) -> None:
        """Run a schedule until it is paused, removed or the app quits.

        A busy database, or another copy of the app running this schedule, delays it.
        """
        from roomkit_tools import ToolError

        key = row["automation_id"]
        current: Row | None = row
        delay = _RETRY_SECONDS
        reread = False
        try:
            while self._running:
                try:
                    if reread:
                        current = self.store.get(key)
                        reread = False
                    if current is None or current["state"] not in ("active", "running"):
                        return
                    updated = await self._run_once(current, profile_id, report)
                    if updated is not None:
                        current = updated
                        delay = _RETRY_SECONDS
                        continue
                    reread = True
                    if self.store.get(key) != current:
                        continue  # paused, or changed elsewhere
                except (sqlite3.Error, OSError, ToolError) as exc:
                    logger.warning("Scheduled task delayed (%s)", type(exc).__name__)
                    reread = True
                if report is not None and not report.done():
                    report.cancel()  # the conversation does not wait for a later run
                await asyncio.sleep(delay)
                delay = min(delay * 2, _RETRY_LIMIT_SECONDS)
        except Exception as exc:
            logger.warning("Scheduled task stopped (%s)", type(exc).__name__)
            self.failed.emit("A scheduled skill stopped. Check Automations.")
        finally:
            if self._workers.get(key) is asyncio.current_task():
                self._workers.pop(key)

    async def _run_once(
        self, row: Row, profile_id: str, report: asyncio.Future[Row] | None
    ) -> Row | None:
        """Wait for the next run, do it and return the schedule. None: read it again."""
        key = row["automation_id"]
        initial = not row.get("history") and row["state"] == "active"
        if not initial and not row["run_requested"] and row["state"] == "active":
            await wait_until(datetime.fromisoformat(row["next_run"]))
        async with self._slot:
            lock = QLockFile(str(self.store.path) + "." + key + ".lock")
            lock.setStaleLockTime(0)
            if not lock.tryLock(0):
                return None
            try:
                allowed = grants(profile_settings(load_settings(), profile_id))
                tool = self.tool(profile_id, allowed)
                recovered = row["state"] == "running"
                if recovered:
                    row = tool.finish(row, False, "Interrupted before completion")
                    if not row:
                        return None
                if not permits(row["proposal"], allowed):
                    tool.commit(local_change(row, "pause"), key)
                    return None
                if recovered:
                    return row
                if initial and not row["run_requested"]:
                    row = tool.commit(local_change(row, "run_now"), key)
                running = tool.claim(row)
                if running is None:
                    return None
                self.changed.emit()
                updated = await self._check(tool, running, profile_id)
                if updated and report is not None and not report.done():
                    report.set_result(updated["history"][-1])
                return updated
            finally:
                lock.unlock()
                self.changed.emit()

    async def _check(self, tool: Any, running: Row, profile_id: str) -> Row | None:
        key = running["automation_id"]
        rule = running["proposal"]

        def still_permitted() -> bool:
            return permits(rule, grants(profile_settings(load_settings(), profile_id)))

        try:
            settings = profile_settings(load_settings(), profile_id)
            allowed = grants(settings)
            if not permits(rule, allowed):
                raise asyncio.CancelledError
            filters = criteria(rule)
            zone = ZoneInfo(rule["schedule"]["timezone"])
            day = datetime.fromisoformat(running["started"]).astimezone(zone).date()
            if isinstance(filters, custom.Criteria):
                async with asyncio.timeout(600):
                    result = await runner.run(
                        filters,
                        allowed.local[filters.skill],
                        settings,
                        day,
                        self._ask,
                        still_permitted,
                    )
            else:
                async with asyncio.timeout(180):
                    filters.on_day(day)
                    result = await self.reader(filters, settings)
            if not self._running or not still_permitted():
                raise asyncio.CancelledError
            row, fresh = self.store.finish(tool, running, result)
        except (asyncio.CancelledError, Exception) as exc:
            revoked = not still_permitted()
            if revoked or isinstance(exc, asyncio.CancelledError):
                stopped = tool.finish(running, False, "Check interrupted")
                if stopped and revoked:
                    tool.commit(local_change(stopped, "pause"), key)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                return None
            logger.debug("Scheduled check failed (%s)", type(exc).__name__)
            reason = (
                str(exc)
                if isinstance(exc, runner.RunError)
                else "Check failed. Verify the selected sources and Tasks model."
            )
            failed: Row | None = tool.finish(running, False, reason)
            return failed
        if fresh:
            self.digest.emit(
                Notification.search(key, rule, row["history"][-1], fresh, profile_id=profile_id)
            )
        return row

    async def stop(self) -> None:
        self._running = False
        self._cancel_restore()
        tasks = list(self._workers.values())
        self._workers.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
