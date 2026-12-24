"""Atomic RoomKit snapshots and a private inventory per scheduled task."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

from roomkit_assistant import notifications
from roomkit_assistant.agent_profiles import CONVERSATION
from roomkit_assistant.alert_channels import AlertStore
from roomkit_assistant.notifications import Notification, Receipt
from roomkit_assistant.skill_tasks.registry import DIGEST
from roomkit_assistant.skill_tasks.search import Result
from roomkit_assistant.skill_tasks.sources import Scan, Source

logger = logging.getLogger(__name__)
type Row = dict[str, Any]


def _decode(key: str, snapshot: str) -> Row:
    """A saved schedule with the fields every reader uses, or ValueError."""
    row = json.loads(snapshot)
    if (
        not isinstance(row, dict)
        or row.get("automation_id") != key
        or not isinstance(row.get("proposal"), dict)
        or not {"state", "next_run", "run_requested"} <= row.keys()
    ):
        raise ValueError("Unexpected schedule")
    return row


def encode(row: Row) -> str:
    return json.dumps(row, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class ProfileStore:
    """Expose one profile to the native tool without changing its snapshot format."""

    store: TaskStore
    profile_id: str

    def entries(self) -> list[Row]:
        return self.store.entries(self.profile_id)

    def replace(self, before: Row | None = None, after: Row | None = None) -> bool:
        return self.store.replace(before, after, profile_id=self.profile_id)


class TaskStore(AlertStore):
    def __init__(self, path: Path) -> None:
        self.path = path
        self._transaction: sqlite3.Connection | None = None
        # Schedules skipped at the last complete read. Their rows are kept.
        self.unreadable: frozenset[str] = frozenset()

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
                "CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, snapshot TEXT NOT NULL, "
                "profile_id TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS seen(job TEXT REFERENCES jobs ON DELETE CASCADE,"
                "identity TEXT NOT NULL, PRIMARY KEY(job,identity))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS messages(job TEXT REFERENCES jobs ON DELETE CASCADE,"
                "started TEXT, body TEXT, title TEXT, PRIMARY KEY(job,started))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS sources(job TEXT REFERENCES jobs ON DELETE CASCADE,"
                "started TEXT, body TEXT, PRIMARY KEY(job,started))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS notifications("
                "source TEXT, stamp TEXT, unread INTEGER NOT NULL, PRIMARY KEY(source,stamp),"
                "FOREIGN KEY(source,stamp) REFERENCES messages(job,started) ON DELETE CASCADE)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS alert_channels("
                "source TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,"
                "desktop INTEGER, voice INTEGER, whatsapp TEXT, revision TEXT)"
            )
            self.ensure_channel_revisions(db)
            self._upgrade(db)
            db.execute(
                "CREATE TABLE IF NOT EXISTS alert_delivery("
                "source TEXT, stamp TEXT, status TEXT, PRIMARY KEY(source,stamp),"
                "FOREIGN KEY(source,stamp) REFERENCES notifications(source,stamp) "
                "ON DELETE CASCADE)"
            )
            yield db

    @staticmethod
    def _upgrade(db: sqlite3.Connection) -> None:
        """Old jobs had global permissions and no record of their originating agent."""
        owner = "SELECT 1 FROM pragma_table_info('jobs') WHERE name='profile_id'"
        if not db.execute(owner).fetchone():
            with db:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute(owner).fetchone():
                    db.execute(
                        "ALTER TABLE jobs ADD COLUMN profile_id TEXT NOT NULL "
                        "DEFAULT 'conversation'"
                    )
        # Keep the title at check time even after the automation is renamed.
        check = "SELECT 1 FROM pragma_table_info('messages') WHERE name='title'"
        if not db.execute(check).fetchone():
            with db:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute(check).fetchone():
                    db.execute("ALTER TABLE messages ADD COLUMN title TEXT")
                    db.execute(
                        "UPDATE messages SET title=(SELECT json_extract(snapshot, "
                        "'$.proposal.title') FROM jobs WHERE id=messages.job)"
                    )

    def notifications(self) -> list[Receipt]:
        if not self.path.exists():
            return []
        with self._open() as db:
            rows = db.execute(
                "SELECT source,stamp,unread,snapshot,body,status,title,profile_id "
                "FROM notifications "
                "LEFT JOIN alert_delivery USING(source,stamp) "
                "JOIN jobs ON id=source JOIN messages ON job=source AND started=stamp"
            )
            result = []
            for key, stamp, unread, snapshot, body, status, title, profile_id in rows:
                try:
                    row = _decode(key, snapshot)
                    check = next(c for c in row["history"] if c["started"] == stamp)
                    matches: list[Result] = list(DIGEST.validate_json(body))
                    rule = row["proposal"]
                    if title:
                        rule["title"] = title
                    event = Notification.search(
                        key, rule, check, matches, status or "", profile_id=profile_id
                    )
                except (KeyError, StopIteration, TypeError, ValueError):
                    logger.warning("Skipped an unreadable schedule result")
                    continue
                result.append((event, bool(unread)))
            return result

    def set_notifications(self, events: list[Notification], unread: bool | None) -> None:
        with self._open() as db:
            notifications.update(db, events, unread)

    def schedules(self, profile_id: str | None = None) -> list[tuple[str, Row]]:
        if not self.path.exists():
            return []
        with self._open() as db:
            rows = db.execute(
                "SELECT id,profile_id,snapshot FROM jobs WHERE ? IS NULL OR profile_id=? "
                "ORDER BY rowid DESC",
                (profile_id, profile_id),
            )
            found, unreadable = [], set()
            for key, owner, snapshot in rows:
                try:
                    found.append((owner, _decode(key, snapshot)))
                except (TypeError, ValueError):
                    logger.warning("Skipped an unreadable schedule")
                    unreadable.add(key)
            if profile_id is None:
                self.unreadable = frozenset(unreadable)
            return found

    def get(self, key: str) -> Row | None:
        with self._open() as db:
            found = db.execute("SELECT snapshot FROM jobs WHERE id=?", (key,)).fetchone()
            return _decode(key, found[0]) if found else None

    def entries(self, profile_id: str | None = None) -> list[Row]:
        return [row for _, row in self.schedules(profile_id)]

    def owner(self, key: str) -> str:
        with self._open() as db:
            row = db.execute("SELECT profile_id FROM jobs WHERE id=?", (key,)).fetchone()
            if row is None:
                raise ValueError("Schedule no longer exists")
            return str(row[0])

    def replace(
        self,
        before: Row | None = None,
        after: Row | None = None,
        *,
        profile_id: str = CONVERSATION,
    ) -> bool:
        with self._open() as db:
            if before is None:
                if after is None:
                    return False
                inserted = (
                    db.execute(
                        "INSERT OR IGNORE INTO jobs(id,snapshot,profile_id) VALUES(?,?,?)",
                        (after["automation_id"], encode(after), profile_id),
                    ).rowcount
                    == 1
                )
                if inserted:
                    self.save_approval(db, after["automation_id"])
                return inserted
            key = before["automation_id"]
            if after is None:
                return (
                    db.execute(
                        "DELETE FROM jobs WHERE id=? AND snapshot=? AND profile_id=?",
                        (key, encode(before), profile_id),
                    ).rowcount
                    == 1
                )
            changed = (
                db.execute(
                    "UPDATE jobs SET snapshot=? WHERE id=? AND snapshot=? AND profile_id=?",
                    (encode(after), key, encode(before), profile_id),
                ).rowcount
                == 1
            )
            if changed:
                self.save_approval(db, key, changed=before["proposal"] != after["proposal"])
            if changed and after["state"] == "paused" and before["state"] != "paused":
                # Revoke a queued delivery while retaining the channels for resume.
                db.execute(
                    "UPDATE alert_channels SET revision=hex(randomblob(16)) WHERE source=?",
                    (key,),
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
                        db.execute(
                            "DELETE FROM sources WHERE job=? AND started=?", (key, run["started"])
                        )
            return changed

    def sources(self, key: str) -> dict[str, list[Source]]:
        with self._open() as db:
            return {
                stamp: [Source.model_validate(item) for item in json.loads(body)]
                for stamp, body in db.execute(
                    "SELECT started,body FROM sources WHERE job=?", (key,)
                )
            }

    def messages(self, key: str) -> dict[str, list[Result]]:
        with self._open() as db:
            return {
                stamp: list(DIGEST.validate_json(body))
                for stamp, body in db.execute(
                    "SELECT started,body FROM messages WHERE job=? ORDER BY rowid DESC", (key,)
                )
            }

    def finish(self, tool: Any, running: Row, scan: Scan) -> tuple[Row, list[Result]]:
        """No await while the native finish operation calls back into replace."""
        key = running["automation_id"]
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            if scan.sources:
                db.execute(
                    "INSERT INTO sources VALUES(?,?,?)",
                    (key, running["started"], json.dumps([s.model_dump() for s in scan.sources])),
                )
            # Only the immediate preview is silent. Resetting the inventory after an
            # edit or recovering from a failed preview does not start a new task.
            preview = not running.get("history")
            fresh: list[Result] = []
            for match in scan.matches:
                # Record all aliases even when one is known, so a syndicated
                # headline cannot reappear later under an edited title.
                inserted = [
                    db.execute(
                        "INSERT OR IGNORE INTO seen VALUES(?,?)",
                        (key, sha256(alias.encode()).hexdigest()),
                    ).rowcount
                    for alias in match.identities
                ]
                if all(inserted):
                    fresh.append(match)
            count = len(fresh)
            kind = "initial" if preview else "new"
            summary = f"{count or 'No'} {kind} {'match' if count == 1 else 'matches'}"
            if scan.briefing:
                summary = "Skill report" if scan.briefing.report else "Daily briefing"
                if scan.briefing.news:
                    summary += f" · {count} new {'article' if count == 1 else 'articles'}"
                fresh.insert(0, scan.briefing)
            if fresh:
                db.execute(
                    "INSERT INTO messages(job,started,body,title) VALUES(?,?,?,?)",
                    (
                        key,
                        running["started"],
                        json.dumps([m.model_dump(mode="json") for m in fresh]),
                        running["proposal"]["title"],
                    ),
                )
            if scan.failed:
                summary = "Check failed. No sources could be verified."
            elif scan.failures:
                summary += " · Some sources could not be verified"
            self._transaction = db
            try:
                updated = tool.finish(running, not scan.failed, summary)
                if updated is None:
                    raise ValueError("Stale result")
            finally:
                self._transaction = None
            if fresh and not preview:
                notifications.record(db, key, running["started"])
            return updated, [] if preview else fresh
