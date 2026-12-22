"""Catalogue and explicit grants for the agent editor. No integration secrets in drafts."""

from __future__ import annotations

from dataclasses import dataclass

from roomkit_assistant import desktop_profiles, tool_catalog
from roomkit_assistant.agent_presets import QUICK_ADD as QUICK_ADD
from roomkit_assistant.widgets.settings.search import normalized

# Only reviewed entries can be added in bulk. New tools, integrations, and
# sensitive actions (such as sending, calling or moving files) stay individual.
_BATCH = frozenset(
    {
        "get_current_date",
        "get_current_time",
        "convert_time",
        "get_roomkit_info",
        "end_conversation",
        "manage_checklist",
        "manage_recipe",
        "show_card",
        "task_progress",
        "list_attitudes",
        "set_attitude",
        "get_route",
        "get_weather",
    }
).union(*QUICK_ADD.values())

_HINTS = {
    "Accounts": "Allow this service with the access selected in Accounts.",
    "MCP servers": "Allow tools, instructions and skills enabled for this server.",
    "CLI tools": "Allow this command with your computer’s permissions.",
    "Skills": "Allow this enabled skill in chat and Live.",
    "ACP projects": "Delegate coding tasks within this project’s access settings.",
}


@dataclass(frozen=True)
class Option:
    key: str
    group: str
    title: str
    hint: str
    blocked: str = ""

    @property
    def external(self) -> bool:
        return self.group in _HINTS

    @property
    def batch(self) -> bool:
        return not self.blocked and self.key in _BATCH

    def matches(self, words: list[str], *, descriptions: bool = False) -> bool:
        if not words:
            return True
        # Opaque integration IDs must not become searchable.
        key = self.key if self.key in tool_catalog.APP_TOOL_NAMES else ""
        hint = self.hint if descriptions else ""
        alias = "Agenda" if self.group == "Calendar and reminders" else ""
        text = normalized(f"{self.title} {self.group} {alias} {key} {hint}")
        return all(word in text for word in words)


def options(settings: dict) -> dict[str, Option]:
    off = tool_catalog.disabled_tools(settings)
    result = {}
    for tool in tool_catalog.CATALOG:
        title, hint = tool.label, tool.description
        if tool.name == "start_conversation_task":
            title = "Background tasks"
            hint = "Allow work during Live and written tasks that continue after Live ends."
        blocked = ""
        if tool.name in off:
            section = (
                "Integrations → Communications"
                if tool.group in tool_catalog.COMMUNICATION_GROUPS
                else "Tools & Skills → Built-in tools"
            )
            blocked = f"Disabled in {section}."
        elif tool.name in tool_catalog.NETWORK_TOOL_NAMES and not settings.get(
            "network_tools_enabled"
        ):
            blocked = "Allow network tools is off in Tools & Skills → Built-in tools."
        elif tool.name == "get_desktop_context" and not settings.get("desktop_context_enabled"):
            blocked = "Desktop sharing is off in Tools & Skills → Built-in tools."
        result[tool.name] = Option(tool.name, tool.group, title, hint, blocked)
    for item in desktop_profiles.integrations(settings):
        # Qt tooltips auto-detect rich text. Keep integration labels literal.
        result[item.key] = Option(
            item.key, item.group, item.title.replace("<", "‹"), _HINTS[item.group]
        )
    return result


def unavailable(key: str) -> Option:
    """Keep a disappeared grant removable without showing its ID."""
    title = {
        "account": "account service",
        "mcp": "MCP server",
        "cli": "CLI tool",
        "acp": "ACP project",
        "skill": "skill",
    }.get(key.partition(":")[0], "tool")
    return Option(
        key,
        "Unavailable",
        f"Unavailable {title}",
        "Remove this permission.",
        "Missing or disabled in Settings.",
    )
