"""Combine local skills and skills served over MCP for one session."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from roomkit_assistant.mcp_manager import MCPManager
    from roomkit_assistant.skill_approval import SkillApprovals
    from roomkit_assistant.toolset import ToolSet

logger = logging.getLogger(__name__)


async def load_skills(
    settings: dict,
    toolset: ToolSet,
    mcp: MCPManager | None,
    approvals: SkillApprovals,
    *,
    loading: Callable[[str], None],
    notice: Callable[[str], None],
    mcp_notice: Callable[[str], None],
) -> Any:
    """The session's skills: the user's own, then those its MCP servers
    publish (``mcp_skills``), once they are connected.  None when none."""
    registry = _local_skills(settings, loading, notice)
    servers = mcp.skill_servers() if mcp is not None else []
    if not servers:
        return registry
    from roomkit_assistant.mcp_skills import add_served_skills

    loading("Reading MCP skills…")
    approvals.set_servers({served.label: served.name for served in servers})
    return await add_served_skills(
        registry,
        servers,
        approve_execution=approvals.approve,
        # A CLI tool starts a program: on a served skill's behalf, it asks first.
        execution_tools=[tool["name"] for tool in toolset.cli],
        notice=mcp_notice,
    )


def _local_skills(
    settings: dict, loading: Callable[[str], None], notice: Callable[[str], None]
) -> Any:
    try:
        from roomkit_assistant.skill_manager import build_registry

        sources = json.loads(settings.get("skill_sources", "[]"))
        enabled = json.loads(settings.get("enabled_skills", "[]"))
        if not sources or not enabled:
            return None
        loading("Loading skills…")
        registry = build_registry(sources, enabled, notice=notice)
        if registry.skill_count == 0:
            return None
        logger.info("Skills loaded: %s", ", ".join(registry.skill_names))
        return registry
    except Exception as exc:
        logger.exception("Failed to load skills")
        notice(f"Skills are off for this session: {exc}")
        return None


def skill_summaries(skills_registry: Any, mcp: MCPManager | None) -> list[dict]:
    skill_info: list[dict] = []
    if skills_registry and skills_registry.skill_count > 0:
        # Keep the publisher's display name in the saved session, including
        # for servers that publish skills without any tools.
        publishers = {}
        if mcp and getattr(skills_registry, "has_served", False):
            publishers = {s.label: s.name for s in mcp.skill_servers()}
        for skill in skills_registry.all_metadata():
            entry = {"name": skill.name, "description": skill.description}
            label, _, path = skill.name.partition(":")
            if path and label in publishers:
                entry["group"] = publishers[label]
            skill_info.append(entry)
    return skill_info
