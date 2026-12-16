"""Local delivery receipts. The corresponding check owns the result and its lifetime."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from roomkit_assistant.event_sources import Observation

if TYPE_CHECKING:
    from roomkit_assistant.follow_ups.model import FollowUp
    from roomkit_assistant.skill_tasks.search import SearchResult


LIMIT = 100


@dataclass(frozen=True)
class Notification(Observation):
    """A delivered result. Use a specific check even if the same rule runs again."""

    stamp: str = ""
    skill: str = ""
    reading: str = ""
    source: str = ""
    links: tuple[tuple[str, str], ...] = ()

    @classmethod
    def search(
        cls, key: str, rule: dict, check: dict, matches: list[SearchResult]
    ) -> Notification:
        links = tuple((m.label, m.url) for m in matches)
        return cls(
            "skill_task",
            rule["title"],
            "\n\n".join(f"{label}\n{url}" for label, url in links),
            "",
            received=datetime.fromisoformat(check["finished"]).astimezone(),
            watch_id=key,
            stamp=check["started"],
            skill=rule["skill"],
            links=links,
        )

    @classmethod
    def matched(cls, item: FollowUp) -> Notification:
        checked = item.checked or item.started
        return cls(
            "follow_up",
            item.proposal.title,
            f"{item.reading} · {item.proposal.host}",
            "",
            received=checked.astimezone(),
            note="Condition met. Scheduled checks stopped.",
            watch_id=item.watch_id,
            stamp=checked.isoformat(),
            reading=item.reading,
            source=item.proposal.host,
        )


@dataclass(frozen=True)
class NotificationPage:
    events: tuple[Notification, ...]


type Receipt = tuple[Notification, bool]


class NotificationStore(Protocol):
    def notifications(self) -> list[Receipt]: ...
    def set_notifications(self, events: list[Notification], unread: bool | None) -> None: ...


def record(db: sqlite3.Connection, key: str, stamp: str) -> None:
    """Only the pointer and read flag live here. Commit with the source result."""
    db.execute("INSERT INTO notifications VALUES(?,?,1)", (key, stamp))
    db.execute(
        "DELETE FROM notifications WHERE rowid IN "
        "(SELECT rowid FROM notifications ORDER BY rowid DESC LIMIT -1 OFFSET ?)",
        (LIMIT,),
    )


def update(db: sqlite3.Connection, events: list[Notification], unread: bool | None) -> None:
    sql = (
        "DELETE FROM notifications"
        if unread is None
        else "UPDATE notifications SET unread=1"
        if unread
        else "UPDATE notifications SET unread=0"
    )
    db.executemany(sql + " WHERE source=? AND stamp=?", [(e.watch_id, e.stamp) for e in events])


class NotificationHistory:
    def __init__(self, watches: NotificationStore, searches: NotificationStore) -> None:
        self.stores = {"follow_up": watches, "skill_task": searches}

    def recent(self) -> list[Receipt]:
        rows = [row for store in self.stores.values() for row in store.notifications()]
        rows.sort(key=lambda row: row[0].received, reverse=True)
        return rows[:LIMIT]

    def change(self, events: list[Notification], unread: bool | None) -> None:
        for channel, store in self.stores.items():
            if selected := [e for e in events if e.channel == channel]:
                store.set_notifications(selected, unread)
