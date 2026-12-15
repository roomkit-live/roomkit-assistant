"""Injectable storage. A stale check cannot overwrite a pause, removal or match."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Protocol

from roomkit_assistant.follow_ups.model import FollowUp

logger = logging.getLogger(__name__)


class FollowUpStore(Protocol):
    def entries(self) -> list[FollowUp]: ...
    def get(self, key: str) -> FollowUp | None: ...
    def insert(self, item: FollowUp) -> bool: ...
    def replace(self, before: FollowUp, after: FollowUp | None) -> bool: ...


class SQLiteFollowUpStore:
    """Keep approved settings and recent numeric attempts. Never store page content."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.touch(mode=0o600)
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS follow_ups "
                "(key TEXT PRIMARY KEY, record TEXT NOT NULL)"
            )
            yield db

    def entries(self) -> list[FollowUp]:
        if not self.path.exists():
            return []
        with self._connect() as db:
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
        with self._connect() as db:
            row = db.execute("SELECT record FROM follow_ups WHERE key=?", (key,)).fetchone()
            if not row:
                return None
            item = FollowUp.model_validate_json(row[0])
            if item.watch_id != key:
                raise ValueError("Mismatched watch ID")
            return item

    def insert(self, item: FollowUp) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO follow_ups(key,record) VALUES(?,?)",
                (item.watch_id, item.model_dump_json()),
            )
            return cursor.rowcount == 1

    def replace(self, before: FollowUp, after: FollowUp | None) -> bool:
        key = before.watch_id
        if after and after.watch_id != key:
            raise ValueError("Follow-up identity changed")
        with self._connect() as db:
            # Compare decoded records so a schema upgrade never invalidates an
            # approved snapshot. The transaction prevents a second writer racing us.
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT record FROM follow_ups WHERE key=?", (key,)).fetchone()
            if not row or FollowUp.model_validate_json(row[0]) != before:
                return False
            if after is None:
                db.execute("DELETE FROM follow_ups WHERE key=?", (key,))
            else:
                db.execute(
                    "UPDATE follow_ups SET record=? WHERE key=?", (after.model_dump_json(), key)
                )
            return True


class WatchStorage:
    """Convert the host's typed records to the roomkit-tools storage contract."""

    def __init__(self, store: FollowUpStore) -> None:
        self.store = store

    def entries(self) -> list[dict[str, Any]]:
        return [item.snapshot() for item in self.store.entries()]

    def replace(
        self, before: dict[str, Any] | None = None, after: dict[str, Any] | None = None
    ) -> bool:
        updated = FollowUp.from_snapshot(after) if after is not None else None
        if before is None:
            return updated is not None and self.store.insert(updated)
        return self.store.replace(FollowUp.from_snapshot(before), updated)
