"""Injectable storage. A stale check cannot overwrite a pause, removal or match."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Protocol

from roomkit_assistant import notifications
from roomkit_assistant.agent_profiles import CONVERSATION
from roomkit_assistant.alert_channels import AlertStore
from roomkit_assistant.follow_ups.model import FollowUp
from roomkit_assistant.notifications import Notification, Receipt

logger = logging.getLogger(__name__)


class FollowUpStore(Protocol):
    def entries(self) -> list[FollowUp]: ...
    def get(self, key: str) -> FollowUp | None: ...
    def insert(self, item: FollowUp) -> bool: ...
    def replace(self, before: FollowUp, after: FollowUp | None) -> bool: ...


class SQLiteFollowUpStore(AlertStore):
    """Keep approved settings and recent numeric attempts. Never store page content."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.touch(mode=0o600)
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute(
                "CREATE TABLE IF NOT EXISTS follow_ups "
                "(key TEXT PRIMARY KEY, record TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS notifications("
                "source TEXT PRIMARY KEY REFERENCES follow_ups(key) ON DELETE CASCADE,"
                "stamp TEXT, unread INTEGER NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS alert_channels("
                "source TEXT PRIMARY KEY REFERENCES follow_ups(key) ON DELETE CASCADE,"
                "desktop INTEGER, voice INTEGER, whatsapp TEXT, revision TEXT)"
            )
            self.ensure_channel_revisions(db)
            db.execute(
                "CREATE TABLE IF NOT EXISTS alert_delivery("
                "source TEXT, stamp TEXT, status TEXT, PRIMARY KEY(source,stamp),"
                "FOREIGN KEY(source) REFERENCES notifications(source) ON DELETE CASCADE)"
            )
            yield db

    def notifications(self) -> list[Receipt]:
        if not self.path.exists():
            return []
        with self._open() as db:
            rows = db.execute(
                "SELECT source,stamp,unread,record,status FROM notifications "
                "LEFT JOIN alert_delivery USING(source,stamp) "
                "JOIN follow_ups ON key=source"
            )
            result = []
            for key, stamp, unread, record, status in rows:
                item = FollowUp.model_validate_json(record)
                if item.state == "matched" and item.watch_id == key:
                    event = Notification.matched(item, status or "")
                    if event.stamp == stamp:
                        result.append((event, bool(unread)))
            return result

    def set_notifications(self, events: list[Notification], unread: bool | None) -> None:
        with self._open() as db:
            notifications.update(db, events, unread)

    def entries(self) -> list[FollowUp]:
        if not self.path.exists():
            return []
        with self._open() as db:
            items = []
            for key, record in db.execute("SELECT key,record FROM follow_ups ORDER BY rowid DESC"):
                try:
                    item = FollowUp.model_validate_json(record)
                    if item.watch_id != key:
                        raise ValueError("Mismatched rule")
                except ValueError:
                    logger.warning("Skipped an unreadable follow-up")
                    continue
                items.append(item)
            return items

    def get(self, key: str) -> FollowUp | None:
        if not self.path.exists():
            return None
        with self._open() as db:
            row = db.execute("SELECT record FROM follow_ups WHERE key=?", (key,)).fetchone()
            if not row:
                return None
            item = FollowUp.model_validate_json(row[0])
            if item.watch_id != key:
                raise ValueError("Mismatched watch ID")
            return item

    def insert(self, item: FollowUp) -> bool:
        with self._open() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO follow_ups(key,record) VALUES(?,?)",
                (item.watch_id, item.record()),
            )
            if cursor.rowcount:
                self.save_approval(db, item.watch_id)
            return cursor.rowcount == 1

    def replace(self, before: FollowUp, after: FollowUp | None) -> bool:
        key = before.watch_id
        if after and after.watch_id != key:
            raise ValueError("Follow-up identity changed")
        with self._open() as db:
            # Compare decoded records so a schema upgrade never invalidates an
            # approved snapshot. The transaction prevents a second writer racing us.
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT record FROM follow_ups WHERE key=?", (key,)).fetchone()
            if not row or FollowUp.model_validate_json(row[0]) != before:
                return False
            if after is None:
                db.execute("DELETE FROM follow_ups WHERE key=?", (key,))
            else:
                db.execute("UPDATE follow_ups SET record=? WHERE key=?", (after.record(), key))
                self.save_approval(db, key, changed=before.proposal != after.proposal)
                if before.state != after.state:
                    db.execute("DELETE FROM notifications WHERE source=?", (key,))
                    if after.state == "matched":
                        notifications.record(db, key, Notification.matched(after).stamp)
            return True


class WatchStorage:
    """Convert the host's typed records to the roomkit-tools storage contract."""

    def __init__(self, store: FollowUpStore, profile_id: str = CONVERSATION) -> None:
        self.store = store
        self.profile_id = profile_id

    def entries(self) -> list[dict[str, Any]]:
        """Only what this agent created."""
        return [
            item.snapshot() for item in self.store.entries() if item.profile_id == self.profile_id
        ]

    def replace(
        self, before: dict[str, Any] | None = None, after: dict[str, Any] | None = None
    ) -> bool:
        updated = FollowUp.from_snapshot(after, self.profile_id) if after is not None else None
        if before is None:
            return updated is not None and self.store.insert(updated)
        return self.store.replace(FollowUp.from_snapshot(before, self.profile_id), updated)
