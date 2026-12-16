"""Run locally approved skill tasks outside conversation lifetimes."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from PySide6.QtCore import QLockFile, QObject, Signal

from roomkit_assistant.follow_ups.service import wait_until
from roomkit_assistant.notifications import Notification
from roomkit_assistant.settings import load_settings
from roomkit_assistant.skill_tasks import briefing
from roomkit_assistant.skill_tasks.model import TaskReview, criteria, grants, permits
from roomkit_assistant.skill_tasks.search import Search
from roomkit_assistant.skill_tasks.sources import Scan
from roomkit_assistant.skill_tasks.store import Row, TaskStore
from roomkit_assistant.skill_tasks.web import scan

logger = logging.getLogger(__name__)
type Reader = Callable[[Search, dict], Awaitable[Scan]]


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

    def __init__(self, store: TaskStore, reader: Reader = run_skill) -> None:
        super().__init__()
        self.store = store
        self.reader = reader
        self._workers: dict[str, asyncio.Task[None]] = {}
        self._slot = asyncio.Semaphore(1)
        self._running = False

    def tool(self) -> Any:
        from roomkit_tools import AutomationTool

        return AutomationTool(
            skills=grants(load_settings()),
            store=self.store,
        )

    def start(self) -> None:
        if self._running or not available():
            return
        self._running = True
        self.settings_changed()

    def settings_changed(self) -> None:
        if not self._running:
            return
        try:
            permitted = grants(load_settings())
            for row in self.store.entries():
                key = row["automation_id"]
                if not permits(row["proposal"], permitted):
                    if worker := self._workers.pop(key, None):
                        worker.cancel()
                    if row["state"] == "active":
                        self.commit(TaskReview(key=key, change=local_change(row, "pause")))
                        continue
                if key not in self._workers:
                    self._arm(row)
        except Exception:
            logger.exception("Could not restore scheduled skills")

    def _arm(self, row: Row, report: asyncio.Future[Row] | None = None) -> None:
        if self._running and row["state"] in ("active", "running"):
            key = row["automation_id"]
            worker = asyncio.ensure_future(self._work(row, report))
            self._workers[key] = worker
            if report is not None:
                # Also release a waiting conversation if cancelled before the worker starts.
                worker.add_done_callback(lambda _: report.cancel())

    def commit(self, review: TaskReview) -> asyncio.Future[Row] | None:
        """Return a receipt for this immediate check, independent of later daily runs."""
        from roomkit_tools import ToolError

        if not self._running:
            raise RuntimeError("Scheduling unavailable")
        if review.action not in ("pause", "remove"):
            if not permits(review.rule, grants(load_settings())):
                raise ValueError("Enable the skill and its requested tools")
            criteria(review.rule)
        if review.action == "create" and any(
            item["proposal"] == review.rule for item in self.store.entries()
        ):
            raise ValueError("This search already exists")
        key = review.key
        try:
            row = self.tool().commit(review.change, key)
        except ToolError as exc:
            raise ValueError("Task changed during review") from exc
        if old := self._workers.pop(key, None):
            old.cancel()
        report: asyncio.Future[Row] | None = None
        if row:
            if review.action in ("create", "run_now"):
                report = asyncio.get_event_loop().create_future()
            self._arm(row, report)
        self.changed.emit()
        return report

    async def _work(self, row: Row, report: asyncio.Future[Row] | None) -> None:
        key = row["automation_id"]
        tool = self.tool()
        try:
            while self._running:
                initial = not row.get("history") and row["state"] == "active"
                if not initial and not row["run_requested"] and row["state"] == "active":
                    await wait_until(datetime.fromisoformat(row["next_run"]))
                async with self._slot:
                    lock = QLockFile(str(self.store.path) + "." + key + ".lock")
                    lock.setStaleLockTime(0)
                    if not lock.tryLock(0):
                        return
                    try:
                        recovered = row["state"] == "running"
                        if recovered:
                            row = tool.finish(row, False, "Interrupted before completion")
                            if not row:
                                return
                        if not permits(row["proposal"], grants(load_settings())):
                            tool.commit(local_change(row, "pause"), key)
                            return
                        if recovered:
                            continue
                        if initial and not row["run_requested"]:
                            row = tool.commit(local_change(row, "run_now"), key)
                        running = tool.claim(row)
                        if running is None:
                            return
                        self.changed.emit()
                        updated = await self._check(tool, running)
                        if not updated:
                            return
                        row = updated
                        if report is not None and not report.done():
                            report.set_result(updated["history"][-1])
                            report = None
                    finally:
                        lock.unlock()
                        self.changed.emit()
        except Exception as exc:
            logger.warning("Scheduled task stopped (%s)", type(exc).__name__)
        finally:
            if self._workers.get(key) is asyncio.current_task():
                self._workers.pop(key)

    async def _check(self, tool: Any, running: Row) -> Row | None:
        key = running["automation_id"]
        rule = running["proposal"]
        try:
            async with asyncio.timeout(180):
                settings = load_settings()
                if not permits(rule, grants(settings)):
                    raise asyncio.CancelledError
                filters = criteria(rule)
                zone = ZoneInfo(rule["schedule"]["timezone"])
                filters.on_day(datetime.fromisoformat(running["started"]).astimezone(zone).date())
                result = await self.reader(filters, settings)
            if not self._running or not permits(rule, grants(load_settings())):
                raise asyncio.CancelledError
            row, fresh = self.store.finish(tool, running, result)
        except asyncio.CancelledError:
            stopped = tool.finish(running, False, "Check interrupted")
            if stopped and not permits(rule, grants(load_settings())):
                tool.commit(local_change(stopped, "pause"), key)
            raise
        except Exception as exc:
            logger.debug("Scheduled search failed (%s)", type(exc).__name__)
            failed: Row | None = tool.finish(
                running, False, "Check failed. Verify the selected sources and Tasks model."
            )
            return failed
        if fresh:
            self.digest.emit(Notification.search(key, rule, row["history"][-1], fresh))
        return row

    async def stop(self) -> None:
        self._running = False
        tasks = list(self._workers.values())
        self._workers.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
