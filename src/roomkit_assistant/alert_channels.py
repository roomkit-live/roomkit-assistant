"""Local alert choices. Keep them outside the model's automation snapshots."""

from __future__ import annotations

import sqlite3
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from uuid import uuid4


@dataclass(frozen=True)
class Channels:
    desktop: bool = True
    voice: bool = False
    whatsapp: str = ""  # Fingerprint of the approved sender and recipient, never a destination.
    revision: str = field(default="", compare=False)

    @property
    def label(self) -> str:
        names = ["Activity"]
        if self.desktop:
            names.append("Desktop")
        if self.voice:
            names.append("Voice")
        if self.whatsapp:
            names.append("WhatsApp")
        return " · ".join(names)


class AlertStore(ABC):
    """Both SQLite stores own their choices and expire them with the schedule."""

    _review: tuple[str, Channels] | None = None

    @abstractmethod
    def _open(self) -> AbstractContextManager[sqlite3.Connection]: ...

    @staticmethod
    def ensure_channel_revisions(db: sqlite3.Connection) -> None:
        """Upgrade the original four-column table before starting any rule transaction."""
        check = "SELECT 1 FROM pragma_table_info('alert_channels') WHERE name='revision'"
        if db.execute(check).fetchone():
            return
        with db:
            db.execute("BEGIN IMMEDIATE")
            # Another Assistant instance may have upgraded the file while we waited.
            if not db.execute(check).fetchone():
                db.execute("ALTER TABLE alert_channels ADD COLUMN revision TEXT")
                db.execute("UPDATE alert_channels SET revision=lower(hex(randomblob(16)))")

    @contextmanager
    def reviewing(self, key: str, channels: Channels) -> Iterator[None]:
        """Scope local consent to the synchronous store callback from RoomKit."""
        self._review = key, channels
        try:
            yield
        finally:
            self._review = None

    def save_approval(self, db: sqlite3.Connection, key: str, *, changed: bool = True) -> None:
        if self._review and self._review[0] == key:
            self._write(db, key, self._review[1])
        elif changed:
            # A replacement never inherits permission to send different content.
            self._write(db, key, Channels())

    @staticmethod
    def _write(db: sqlite3.Connection, key: str, choices: Channels) -> None:
        db.execute(
            "INSERT OR REPLACE INTO alert_channels(source,desktop,voice,whatsapp,revision) "
            "VALUES(?,?,?,?,?)",
            (key, choices.desktop, choices.voice, choices.whatsapp, uuid4().hex),
        )

    def channels(self, key: str) -> Channels:
        with self._open() as db:
            row = db.execute(
                "SELECT desktop,voice,whatsapp,revision FROM alert_channels WHERE source=?", (key,)
            ).fetchone()
            return Channels(bool(row[0]), bool(row[1]), row[2], row[3]) if row else Channels()

    def edit_channels(self, key: str, choices: Channels, *, expected: str) -> None:
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT revision FROM alert_channels WHERE source=?", (key,)
            ).fetchone()
            if (row[0] if row else "") != expected:
                raise ValueError("Alert settings changed during review")
            self._write(db, key, choices)

    def claim_delivery(self, key: str, stamp: str, fallback: str) -> bool:
        """Reserve a single attempt. A crash cannot turn a pending send into a retry."""
        with self._open() as db:
            return (
                db.execute(
                    "INSERT OR IGNORE INTO alert_delivery "
                    "SELECT source,stamp,? FROM notifications WHERE source=? AND stamp=?",
                    (fallback, key, stamp),
                ).rowcount
                == 1
            )

    def can_send(self, key: str, stamp: str, choices: Channels) -> bool:
        with self._open() as db:
            return bool(
                choices.whatsapp
                and db.execute(
                    "SELECT 1 FROM notifications JOIN alert_channels USING(source) "
                    "WHERE source=? AND stamp=? AND whatsapp=? AND revision=?",
                    (key, stamp, choices.whatsapp, choices.revision),
                ).fetchone()
            )

    def note_delivery(self, key: str, stamp: str, status: str) -> None:
        with self._open() as db:
            db.execute(
                "UPDATE alert_delivery SET status=? WHERE source=? AND stamp=?",
                (status, key, stamp),
            )
