"""Resolve a desktop conversation's agent before opening any providers or tools."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass

from roomkit_assistant import account_config, tool_catalog
from roomkit_assistant.acp_projects import acp_projects
from roomkit_assistant.agent_profiles import CONVERSATION, VOICE_KEYS, AgentLibrary, AgentProfile
from roomkit_assistant.cli_tools_config import enabled_cli_tools
from roomkit_assistant.conversations import Conversation
from roomkit_assistant.mcp_config import enabled_mcp_servers
from roomkit_assistant.settings import load_setting

SETTING = "conversation_profile_id"
MISSING = "This agent is unavailable. Choose an agent for a new conversation."
NOT_SAVED = (
    "The default agent does not save conversations. Choose a saved conversation, or another "
    "default agent in Settings → Conversation."
)


def selected(settings: dict) -> AgentProfile | None:
    key = settings.get(SETTING, CONVERSATION)
    if key == CONVERSATION:
        return None
    library = AgentLibrary.read(settings.get("agent_profiles", ""))
    profile = library.by_id().get(key) if isinstance(key, str) else None
    if not profile:
        raise ValueError(MISSING)
    return profile


def new_thread() -> Conversation:
    """A conversation the app opens itself, with the user's default agent and its memory."""
    profile = selected({key: load_setting(key) for key in (SETTING, "agent_profiles")})
    if profile is None:
        return Conversation()
    return Conversation(profile_id=profile.id, persistent=profile.memory.desktop == "inherit")


@dataclass(frozen=True)
class Integration:
    group: str
    key: str
    title: str
    setting: str
    entry: dict | str


def _list(raw: object) -> list:
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return []
    return parsed if isinstance(parsed, list) else []


def integrations(settings: dict) -> Iterator[Integration]:
    """Only a stable reference, never a command, credential or path, enters a profile."""
    for group, setting, prefix, enabled in (
        ("Accounts", account_config.SETTING, "account", account_config.enabled),
        ("MCP servers", "mcp_servers", "mcp", enabled_mcp_servers),
        ("CLI tools", "cli_tools", "cli", enabled_cli_tools),
    ):
        rows = enabled(settings.get(setting, "[]"))
        ids = [row.get("id") for row in rows]
        for row, key in zip(rows, ids, strict=True):
            if isinstance(key, str) and key.strip() and ids.count(key) == 1:
                yield Integration(
                    group, f"{prefix}:{key}", str(row.get("name") or group), setting, row
                )
    for name in _list(settings.get("enabled_skills")):
        if isinstance(name, str) and name:
            yield Integration("Skills", f"skill:{name}", name, "enabled_skills", name)
    for row in _list(settings.get("acp_projects")):
        if projects := acp_projects({"acp_projects": json.dumps([row])}):
            project = projects[0]
            yield Integration(
                "ACP projects", f"acp:{project.channel_id}", project.name, "acp_projects", row
            )


def tool_settings(settings: dict, profile: AgentProfile) -> dict:
    """Apply the profile's grants without changing the model used by scheduled tasks."""
    grants = set(profile.tools)
    allowed = {
        entry.name
        for entry in tool_catalog.CATALOG
        if entry.name in grants and profile.permissions.rule(entry.name).conversation != "deny"
    }
    disabled = tool_catalog.disabled_tools(settings)
    if "get_current_date" in allowed and "get_current_date" not in disabled:
        allowed.add("get_date_info")
    permitted: dict[str, list] = {
        "cli_tools": [],
        "mcp_servers": [],
        account_config.SETTING: [],
        "enabled_skills": [],
        "acp_projects": [],
    }
    for item in integrations(settings):
        if item.key not in grants:
            continue
        if (
            item.setting == "cli_tools"
            and profile.permissions.rule(item.key).conversation == "deny"
        ):
            # Even discovery runs the configured program with --help.
            continue
        permitted[item.setting].append(item.entry)
    if permitted["acp_projects"]:
        allowed.add("coding_task_models")
    off = disabled | (tool_catalog.APP_TOOL_NAMES - allowed)
    if profile.memory.desktop == "session":
        off = off | {"recall_conversations"}
    return {
        **settings,
        **{key: json.dumps(rows) for key, rows in permitted.items()},
        SETTING: profile.id,
        "_tool_profile": profile.model_dump_json(
            include={"id", "name", "instructions", "tools", "permissions"}
        ),
        "disabled_tools": tool_catalog.stored(off),
    }


def session_settings(settings: dict, profile: AgentProfile, *, typed: bool) -> dict:
    """Narrow one session's snapshot. Never write these restrictions to global settings."""
    name = profile.display_name.strip() or profile.name
    prompt = f"Your name is {name!r}. You are the user's personal AI assistant."
    if profile.instructions.strip():
        prompt += "\n\n" + profile.instructions.strip()
    scoped: dict = {
        **tool_settings(settings, profile),
        "system_prompt": prompt,
        "selected_attitude": profile.personality,
        "vc_agent_name": name,
        "vc_agent_role": profile.instructions,
    }
    off = tool_catalog.disabled_tools(scoped)
    if profile.memory.desktop == "session":
        scoped["conversation_memory"] = False
    if "start_conversation_task" in off:
        scoped["vc_background"] = False
    elif profile.permissions.rule("start_conversation_task").conversation == "ask":
        # The SDK's short-lived work_in_background bypasses our confirmation path.
        # Keep the app's reviewed start_conversation_task available.
        scoped["_review_background"] = True
    if "get_desktop_context" in off or (
        profile.permissions.rule("get_desktop_context").conversation == "ask"
        and (typed or settings.get("conversation_mode") == "voice_channel")
    ):
        scoped["desktop_context_enabled"] = False
    if "telephony_call" in off:
        scoped["phone_enabled"] = False
    if profile.provider and not typed:
        model, voice = VOICE_KEYS[profile.provider]
        scoped["_desktop_voice_defaults"] = {
            k: settings[k]
            for k in ("conversation_mode", "provider", model, voice)
            if k in settings
        }
        scoped.update(
            {
                "conversation_mode": "realtime",
                "provider": profile.provider,
                model: profile.model,
                voice: profile.voice,
            }
        )
    return profile.text_settings(scoped) if typed else scoped


def profile_settings(settings: dict, profile_id: str) -> dict:
    """Resolve the saved owner of an automation, independent of today's default agent."""
    scoped = {**settings, SETTING: profile_id}
    try:
        profile = selected(scoped)
    except ValueError:
        # An unavailable profile must never fall back to Conversation.
        return {"disabled_tools": tool_catalog.stored(tool_catalog.APP_TOOL_NAMES)}
    return tool_settings(scoped, profile) if profile else scoped


def session_scope(
    settings: dict, session: dict | None, off: frozenset[str]
) -> tuple[str, dict, frozenset[str]]:
    """The agent of a session, its settings as they are now, and every tool off for either."""
    session = session or {}
    profile_id = session.get(SETTING, CONVERSATION)
    scoped = profile_settings(settings, profile_id)
    off = off | tool_catalog.disabled_tools(scoped) | tool_catalog.disabled_tools(session)
    return profile_id, scoped, off
