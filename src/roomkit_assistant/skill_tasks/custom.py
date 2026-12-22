"""Bind a scheduled SKILL.md to its reviewed source and autonomous tools."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import Field

from roomkit_assistant import desktop_profiles, file_tools, skill_manager, tool_catalog
from roomkit_assistant.agent_profiles import AgentProfile
from roomkit_assistant.cards.schema import Data
from roomkit_assistant.skill_tasks.search import Preview
from roomkit_assistant.web_tools import WEB_TOOL_NAMES

if TYPE_CHECKING:
    from roomkit.skills import Skill

logger = logging.getLogger(__name__)
FILES = frozenset(file_tools.FILE_TOOL_NAMES) - frozenset(file_tools.FILE_CHANGE_TOOL_NAMES)


class Request(Data):
    task: str = Field(min_length=1, max_length=1200)
    tools: tuple[str, ...] = ()


class Criteria(Request):
    """Only the host supplies the skill identity and revision."""

    skill: str
    revision: str = Field(pattern="^[a-f0-9]{64}$")

    @property
    def plan(self) -> str:
        return self.task

    @property
    def preview(self) -> Preview:
        tools = ", ".join(self.tools) or "None"
        return Preview(
            "Custom skill", self.skill, self.task, self.skill, f"Autonomous tools · {tools}"
        )


@dataclass(frozen=True)
class Binding:
    skill: Skill
    profile: AgentProfile | None
    folders: tuple[str, ...]
    servers: dict[str, dict]
    origins: dict[str, tuple[str, str]]
    offered: tuple[str, ...]

    def revision(self, tools: tuple[str, ...]) -> str:
        # Bind only the selected resources. Never persist server credentials or skill text.
        scope = {
            "agent": (self.profile.name, self.profile.instructions) if self.profile else None,
            "path": str(self.skill.path.resolve()),
            "body": self.skill.instructions,
            "requires": self.skill.metadata.required_tool_names,
            "gates": self.skill.metadata.gated_tool_names,
            "folders": self.folders if FILES.intersection(tools) else (),
            "servers": {
                name: self.servers[self.origins[name][0]] for name in tools if name in self.origins
            },
        }
        return hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()

    def approve(self, raw: str, allowed: list[str]) -> Criteria:
        request = Request.model_validate_json(raw)
        task = request.task.strip()
        tools = tuple(sorted(set(request.tools) | set(self.skill.metadata.required_tool_names)))
        if not task or not set(tools).issubset(allowed):
            raise ValueError("Choose only autonomous tools available to this profile")
        return Criteria(
            skill=self.skill.name, task=task, tools=tools, revision=self.revision(tools)
        )

    def resources(self, tools: tuple[str, ...]) -> str:
        labels = [f"Agent · {self.profile.name if self.profile else 'Conversation'}"]
        if FILES.intersection(tools):
            labels.append("Folders · " + ", ".join(self.folders))
        if self.profile:
            for name in tools:
                key, operation = self.origins.get(name, (name, ""))
                mode = self.profile.permissions.rule(key, operation).autonomous
                label = "Ask each time" if mode == "ask" else "Allow"
                origin = (self.servers[key].get("name") or key) if operation else ""
                labels.append(" · ".join(filter(None, (name, origin, label))))
        return "\n".join(labels)


def discover(settings: dict, names: list[str], off: frozenset[str]) -> dict[str, Binding]:
    """Discover configured, enabled local skills without starting any integration."""
    if not names or not settings.get("skill_sources"):
        return {}
    try:
        sources = json.loads(settings["skill_sources"])
        if not isinstance(sources, list) or not sources:
            return {}
        registry = skill_manager.build_registry(sources, names)
        profile = (
            AgentProfile.model_validate_json(settings["_tool_profile"])
            if settings.get("_tool_profile")
            else None
        )
        offered: set[str] = set()
        origins: dict[str, tuple[str, str]] = {}
        servers: dict[str, dict] = {}
        folders: tuple[str, ...] = ()
        if profile:
            for name in FILES.union(WEB_TOOL_NAMES) - off:
                if name in profile.tools and profile.permissions.rule(name).autonomous != "deny":
                    offered.add(name)
            if FILES.intersection(offered):
                folders = tuple(map(str, file_tools.reachable_folders(settings)))
                if not folders:
                    offered.difference_update(FILES)
            ambiguous = set()
            for item in desktop_profiles.integrations(settings):
                if item.setting != "mcp_servers" or item.key not in profile.tools:
                    continue
                if not isinstance(item.entry, dict):
                    continue
                for op, rule in profile.permissions.operations.get(item.key, {}).items():
                    if rule.autonomous == "deny" or op in tool_catalog.APP_TOOL_NAMES:
                        continue
                    if op in origins:
                        ambiguous.add(op)
                    origins[op] = (item.key, op)
                    servers[item.key] = item.entry
            for op in ambiguous:
                del origins[op]
            offered.update(origins)
        result = {}
        for name in registry.skill_names:
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", name) or name not in names:
                continue
            skill = registry.get_skill(name)
            if not skill or not skill.instructions.strip():
                continue
            meta = skill.metadata
            eligible = tuple(
                sorted(
                    t
                    for t in offered
                    if not meta.gated_tool_names or meta.gates(t) or t in meta.required_tool_names
                )
            )
            result[name] = Binding(skill, profile, folders, servers, origins, eligible)
        return result
    except Exception as exc:
        # A broken source cannot disable the reviewed built-in schedules.
        logger.warning("Could not load scheduled skills (%s)", type(exc).__name__)
        return {}
