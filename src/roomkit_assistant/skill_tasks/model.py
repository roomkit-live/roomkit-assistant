"""Trusted local task proposals. Scheduled skills can only use their reviewed grants."""

from __future__ import annotations

import json
import re
from datetime import datetime

from roomkit_assistant import desktop_profiles, tool_catalog
from roomkit_assistant.agent_profiles import CONVERSATION
from roomkit_assistant.cards.schema import Snapshot
from roomkit_assistant.skill_tasks import custom
from roomkit_assistant.skill_tasks.briefing import Criteria as Briefing
from roomkit_assistant.skill_tasks.registry import SEARCHES
from roomkit_assistant.skill_tasks.search import Search
from roomkit_assistant.skill_tasks.store import Row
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


def _configured(settings: dict) -> tuple[str, ...]:
    try:
        skills = json.loads(settings.get("enabled_skills") or "[]")
    except (TypeError, ValueError):
        return ()
    if not isinstance(skills, list):
        return ()
    return tuple(name for name in skills if isinstance(name, str))


class Grants(dict[str, list[str]]):
    """The native scheduler sees only names. The host keeps the resolved sources."""

    def __init__(self, settings: dict, off: frozenset[str]) -> None:
        super().__init__()
        self.selected = _configured(settings)
        # The two follow-up skills instruct the model to create a watch, never a daily task.
        names = [
            name
            for name in self.selected
            if name not in SEARCHES and name not in {"price-watch", "stock-watch"}
        ]
        self.local = custom.discover(settings, names, off) if NAME not in off else {}

    def permits(self, name: str, tools: tuple[str, ...], revision: str = "") -> bool:
        if name not in self or not set(tools).issubset(self[name]):
            return False
        if name in SEARCHES:
            return not revision
        return name in self.local and self.local[name].revision(tools) == revision


def enabled(settings: dict) -> tuple[str, ...]:
    available = Grants(settings, frozenset())
    return tuple(n for n in SEARCHES if n in available.selected) + tuple(available.local)


def profile_settings(settings: dict, profile_id: str) -> dict:
    """Resolve the saved owner, independent of today's default conversation."""
    scoped = {**settings, desktop_profiles.SETTING: profile_id}
    try:
        profile = desktop_profiles.selected(scoped)
    except ValueError:
        # An unavailable profile must never fall back to Conversation.
        return {"disabled_tools": tool_catalog.stored(tool_catalog.APP_TOOL_NAMES)}
    return desktop_profiles.tool_settings(scoped, profile) if profile else scoped


def session_permissions(
    settings: dict, session: dict | None, off: frozenset[str]
) -> tuple[str, frozenset[str], Grants]:
    """Apply revocations immediately and keep the session's original upper bound."""
    session = session or {}
    profile_id = session.get(desktop_profiles.SETTING, CONVERSATION)
    scoped = profile_settings(settings, profile_id)
    off = off | tool_catalog.disabled_tools(scoped) | tool_catalog.disabled_tools(session)
    skills = grants(scoped, off)
    if profile_id != CONVERSATION or "enabled_skills" in session:
        original = grants(session, off)
        for name in list(skills):
            if name not in original:
                del skills[name]
                continue
            shared = [tool for tool in skills[name] if tool in original[name]]
            if name in skills.local:
                current = skills.local[name]
                previous = original.local[name]
                if not set(current.skill.metadata.required_tool_names).issubset(
                    shared
                ) or current.revision(tuple(shared)) != previous.revision(tuple(shared)):
                    del skills[name]
                    continue
            elif not shared:
                del skills[name]
                continue
            skills[name] = shared
    return profile_id, off, skills


def grants(settings: dict, off: frozenset[str] = frozenset()) -> Grants:
    off = off | tool_catalog.disabled_tools(settings)
    allowed = Grants(settings, off)
    if NAME in off:
        return allowed
    web = [] if off.intersection(WEB_TOOL_NAMES) else list(WEB_TOOL_NAMES)
    for name in SEARCHES:
        if name not in allowed.selected:
            continue
        tools = web.copy()
        if name == Briefing.skill:
            if "get_weather" not in off:
                tools.append("get_weather")
            if "get_agenda" not in off and settings.get("calendar_provider"):
                tools.append("get_agenda")
        if tools:
            allowed[name] = tools
    for name, binding in allowed.local.items():
        if set(binding.skill.metadata.required_tool_names).issubset(binding.offered):
            allowed[name] = list(binding.offered)
    return allowed


def permits(rule: Row, allowed: Grants) -> bool:
    if rule["skill"] in SEARCHES:
        return allowed.permits(rule["skill"], tuple(rule["allowed_tools"]))
    try:
        custom_rule = criteria(rule)
        return isinstance(custom_rule, custom.Criteria) and allowed.permits(
            custom_rule.skill, custom_rule.tools, custom_rule.revision
        )
    except (KeyError, TypeError, ValueError):
        return False


def criteria(rule: Row) -> Search | custom.Criteria:
    search = SEARCHES.get(rule["skill"])
    daily(rule)
    filters: Search | custom.Criteria
    if search is None:
        filters = custom.Criteria.model_validate_json(rule["instructions"])
        if filters.skill != rule["skill"]:
            raise ValueError("Unexpected skill")
    else:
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
    # None denotes an action from the local Automations panel.
    profile_id: str | None = None

    @property
    def action(self) -> str:
        return str(self.change["action"])

    @property
    def rule(self) -> Row:
        rule: Row = self.change["proposal"] or self.change["automations"][0]["proposal"]
        return rule

    @property
    def action_label(self) -> str:
        if self.rule["skill"] not in SEARCHES:
            if self.action == "create":
                return "Schedule skill"
            if self.action == "update":
                return "Update schedule"
        if self.rule["skill"] == Briefing.skill:
            if self.action == "create":
                return "Start briefing"
            if self.action == "update":
                return "Update briefing"
        return ACTIONS[self.action]

    @property
    def title(self) -> str:
        return str(self.rule["title"])
