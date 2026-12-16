"""Atomic RoomKit snapshots and a private inventory per scheduled task."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Any

from roomkit_assistant.skill_tasks.registry import DIGEST
from roomkit_assistant.skill_tasks.search import SearchResult

type Row = dict[str, Any]


def encode(row: Row) -> str:
    return json.dumps(row, sort_keys=True, separators=(",", ":"))


class TaskStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._transaction: sqlite3.Connection | None = None

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        if self._transaction is not None:
            yield self._transaction
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.touch(mode=0o600)
        with closing(sqlite3.connect(self.path, timeout=0.25)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute(
                "CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, snapshot TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS seen(job TEXT REFERENCES jobs ON DELETE CASCADE,"
                "identity TEXT NOT NULL, PRIMARY KEY(job,identity))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS messages(job TEXT REFERENCES jobs ON DELETE CASCADE,"
                "started TEXT, body TEXT, PRIMARY KEY(job,started))"
            )
            yield db

    def entries(self) -> list[Row]:
        if not self.path.exists():
            return []
        with self._open() as db:
            return [
                json.loads(r[0])
                for r in db.execute("SELECT snapshot FROM jobs ORDER BY rowid DESC")
            ]

    def replace(self, before: Row | None = None, after: Row | None = None) -> bool:
        with self._open() as db:
            if before is None:
                if after is None:
                    return False
                return (
                    db.execute(
                        "INSERT OR IGNORE INTO jobs VALUES(?,?)",
                        (after["automation_id"], encode(after)),
                    ).rowcount
                    == 1
                )
            key = before["automation_id"]
            if after is None:
                return (
                    db.execute(
                        "DELETE FROM jobs WHERE id=? AND snapshot=?", (key, encode(before))
                    ).rowcount
                    == 1
                )
            changed = (
                db.execute(
                    "UPDATE jobs SET snapshot=? WHERE id=? AND snapshot=?",
                    (encode(after), key, encode(before)),
                ).rowcount
                == 1
            )
            # Existing searches may serialize the same fields in a different order.
            if changed and json.loads(before["proposal"]["instructions"]) != json.loads(
                after["proposal"]["instructions"]
            ):
                db.execute("DELETE FROM seen WHERE job=?", (key,))
            if changed and before.get("history"):
                retained = {run["started"] for run in after.get("history", [])}
                for run in before["history"]:
                    if run["started"] not in retained:
                        db.execute(
                            "DELETE FROM messages WHERE job=? AND started=?", (key, run["started"])
                        )
            return changed

    def messages(self, key: str) -> dict[str, list[SearchResult]]:
        with self._open() as db:
            return {
                stamp: list(DIGEST.validate_json(body))
                for stamp, body in db.execute(
                    "SELECT started,body FROM messages WHERE job=? ORDER BY rowid DESC", (key,)
                )
            }

    def finish(
        self, tool: Any, running: Row, matches: list[SearchResult], failed: int
    ) -> tuple[Row, list[SearchResult]]:
        """No await while the native finish operation calls back into replace."""
        key = running["automation_id"]
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            first = db.execute("INSERT OR IGNORE INTO seen VALUES(?, '')", (key,)).rowcount
            fresh = []
            for match in matches:
                identity = sha256(match.url.encode()).hexdigest()
                if db.execute("INSERT OR IGNORE INTO seen VALUES(?,?)", (key, identity)).rowcount:
                    fresh.append(match)
            count = len(fresh)
            kind = "initial" if first else "new"
            summary = f"{count or 'No'} {kind} {'match' if count == 1 else 'matches'}"
            if fresh:
                db.execute(
                    "INSERT INTO messages VALUES(?,?,?)",
                    (
                        key,
                        running["started"],
                        json.dumps([m.model_dump(mode="json") for m in fresh]),
                    ),
                )
            if failed:
                summary += (
                    " · 1 page unavailable" if failed == 1 else f" · {failed} pages unavailable"
                )
            self._transaction = db
            try:
                updated = tool.finish(running, True, summary)
                if updated is None:
                    raise ValueError("Stale result")
            finally:
                self._transaction = None
            # First results stay in history without generating a daily notification.
            return updated, [] if first else fresh
