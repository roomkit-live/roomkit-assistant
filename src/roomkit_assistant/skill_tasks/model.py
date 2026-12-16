"""Trusted local task proposals. Scheduled skills can only use their reviewed grants."""

from __future__ import annotations

import json
import re
from datetime import datetime

from roomkit_assistant.cards.schema import Snapshot
from roomkit_assistant.skill_tasks.briefing import Criteria as Briefing
from roomkit_assistant.skill_tasks.registry import SEARCHES
from roomkit_assistant.skill_tasks.search import Search
from roomkit_assistant.skill_tasks.store import Row
from roomkit_assistant.tool_catalog import disabled_tools
from roomkit_assistant.web_tools import WEB_TOOL_NAMES

NAME = "manage_automations"
ACTIONS = {
    "create": "Start search",
    "pause": "Pause",
    "resume": "Resume",
    "remove": "Remove",
    "run_now": "Check now",
    "update": "Update search",
}


def grants(settings: dict, off: frozenset[str] = frozenset()) -> dict[str, list[str]]:
    off = off | disabled_tools(settings)
    if NAME in off:
        return {}
    try:
        skills = json.loads(settings.get("enabled_skills") or "[]")
    except (TypeError, ValueError):
        return {}
    web = [] if off.intersection(WEB_TOOL_NAMES) else list(WEB_TOOL_NAMES)
    allowed = {}
    for name in SEARCHES:
        if not isinstance(skills, list) or name not in skills:
            continue
        tools = web.copy()
        if name == Briefing.skill:
            if "get_weather" not in off:
                tools.append("get_weather")
            if "get_agenda" not in off and settings.get("calendar_provider"):
                tools.append("get_agenda")
        if tools:
            allowed[name] = tools
    return allowed


def permits(rule: Row, allowed: dict[str, list[str]]) -> bool:
    return rule["skill"] in allowed and set(rule["allowed_tools"]) <= set(allowed[rule["skill"]])


def criteria(rule: Row) -> Search:
    search = SEARCHES.get(rule["skill"])
    if search is None:
        raise ValueError("Unknown skill")
    daily(rule)
    filters = search.model_validate_json(rule["instructions"])
    if sorted(rule["allowed_tools"]) != sorted(filters.tools):
        raise ValueError("Unexpected tools")
    return filters


def daily(rule: Row, *, compact: bool = False) -> str:
    schedule = rule["schedule"]
    match = re.fullmatch(r"([0-9]{1,2}) ([0-9]{1,2}) [*] [*] [*]", schedule.get("cron", ""))
    if not match or not schedule.get("timezone"):
        raise ValueError("Use a daily local time")
    minute, hour = map(int, match.groups())
    time = f"Daily at {hour:02}:{minute:02}"
    return time if compact else f"{time} · {schedule['timezone']}"


def local_time(instant: str) -> str:
    return datetime.fromisoformat(instant).astimezone().strftime("%b %d, %H:%M")


class TaskReview(Snapshot):
    kind = "skill_task"
    key: str
    change: Row

    @property
    def action(self) -> str:
        return str(self.change["action"])

    @property
    def rule(self) -> Row:
        rule: Row = self.change["proposal"] or self.change["automations"][0]["proposal"]
        return rule

    @property
    def action_label(self) -> str:
        if self.rule["skill"] == Briefing.skill:
            if self.action == "create":
                return "Start briefing"
            if self.action == "update":
                return "Update briefing"
        return ACTIONS[self.action]

    @property
    def title(self) -> str:
        return str(self.rule["title"])
