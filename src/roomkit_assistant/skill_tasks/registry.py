"""Scheduled skills supported by this host. Only enabled skills are exposed."""

from __future__ import annotations

from pydantic import TypeAdapter

from roomkit_assistant.skill_tasks import jobs, rentals
from roomkit_assistant.skill_tasks.search import Search

SEARCHES: dict[str, type[Search]] = {c.skill: c for c in (rentals.Criteria, jobs.Criteria)}
DIGEST = TypeAdapter(list[rentals.Match | jobs.Match])
