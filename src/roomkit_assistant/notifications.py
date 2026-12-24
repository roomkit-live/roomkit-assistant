"""Local delivery receipts. The corresponding check owns the result and its lifetime."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from roomkit_assistant.agent_profiles import CONVERSATION
from roomkit_assistant.event_sources import Observation

if TYPE_CHECKING:
    from roomkit_assistant.follow_ups.model import FollowUp
    from roomkit_assistant.skill_tasks.search import Result


LIMIT = 100


@dataclass(frozen=True)
class Notification(Observation):
    """A delivered result. Use a specific check even if the same rule runs again."""

    delivery: str = field(default="", compare=False)
    stamp: str = ""
    skill: str = ""
    briefing: str = ""
    skill_revision: str = ""
    shareable: bool = True
    required: tuple[str, ...] = ()
    reading: str = ""
    source: str = ""
    links: tuple[tuple[str, str], ...] = ()
    profile_id: str = CONVERSATION

    @classmethod
    def search(
        cls,
        key: str,
        rule: dict,
        check: dict,
        matches: list[Result],
        delivery: str = "",
        *,
        profile_id: str = CONVERSATION,
    ) -> Notification:
        from roomkit_assistant.skill_tasks.search import Brief, SearchResult

        links = tuple((m.label, m.url) for m in matches if isinstance(m, SearchResult))
        brief = next((m for m in matches if isinstance(m, Brief)), None)
        text = brief.label if brief else ""
        revision = (
            json.loads(rule["instructions"]).get("revision", "")
            if brief and brief.revision
            else ""
        )
        if brief and brief.news and not links:
            text += "\nNo new verified headlines."
        detail = [text, *(f"{label}\n{url}" for label, url in links)]
        return cls(
            "skill_task",
            rule["title"],
            "\n\n".join(filter(None, detail)),
            "",
            received=datetime.fromisoformat(check["finished"]).astimezone(),
            watch_id=key,
            delivery=delivery,
            stamp=check["started"],
            skill=rule["skill"],
            briefing=text,
            skill_revision=brief.revision if brief else "",
            shareable=not brief or brief.can_share(tuple(rule.get("allowed_tools", ())), revision),
            required=brief.required if brief else tuple(rule.get("allowed_tools", ())),
            links=links,
            profile_id=profile_id,
        )

    @classmethod
    def matched(cls, item: FollowUp, delivery: str = "") -> Notification:
        checked = item.checked or item.started
        return cls(
            "follow_up",
            item.proposal.title,
            f"{item.reading} · {item.proposal.host}",
            "",
            received=checked.astimezone(),
            note="Condition met. Scheduled checks stopped.",
            watch_id=item.watch_id,
            delivery=delivery,
            stamp=checked.isoformat(),
            reading=item.reading,
            source=item.proposal.host,
            profile_id=item.profile_id,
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
