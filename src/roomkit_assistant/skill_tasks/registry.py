"""Scheduled skills supported by this host. Only enabled skills are exposed."""

from __future__ import annotations

from pydantic import TypeAdapter

from roomkit_assistant.skill_tasks import briefing, deals, events, jobs, news, rentals
from roomkit_assistant.skill_tasks.search import Brief, Search

SEARCHES: dict[str, type[Search]] = {
    c.skill: c
    for c in (
        rentals.Criteria,
        jobs.Criteria,
        news.Criteria,
        deals.Criteria,
        events.Criteria,
        briefing.Criteria,
    )
}
DIGEST = TypeAdapter(
    list[rentals.Match | jobs.Match | news.Match | deals.Match | events.Match | Brief]
)
