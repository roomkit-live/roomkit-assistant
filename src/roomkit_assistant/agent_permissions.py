"""Local permission checks for a new session. Never start a model, tool or device."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from roomkit_assistant import (
    agenda_tools,
    desktop_profiles,
    file_tools,
    home_control,
    home_sources,
    message_backends,
    tool_catalog,
    web_tools,
)
from roomkit_assistant.agent_profiles import CONVERSATION, AgentProfile
from roomkit_assistant.features import REALTIME_PROVIDER_FEATURES, is_available
from roomkit_assistant.memory import memory_active
from roomkit_assistant.native_realtime import NATIVE_GEMINI
from roomkit_assistant.providers import llm_settings, tools_enabled
from roomkit_assistant.text_chat import image_chat_unavailable, text_chat_unavailable

TOOLS = "tools_skills:tools"
COMMUNICATIONS = "integrations:communications"
TEXT = "conversation:text"
VOICE = "conversation:voice"


@dataclass(frozen=True)
class Permission:
    state: Literal["Allowed", "Off", "Check", "—"]
    reason: str
    target: str = ""
    focus: str = ""


def off(reason: str, target: str, focus: str = "") -> Permission:
    return Permission("Off", reason, target, focus)


def text_problem(settings: dict, target: str = TEXT) -> Permission | None:
    reason = text_chat_unavailable(settings)
    if not reason:
        return None
    if settings.get("_text_agent_id") and target == TEXT and "server" not in reason:
        target = "profile:text"
    return off(reason, "providers" if "key" in reason or "Sign in" in reason else target)


def voice_problem(settings: dict) -> Permission | None:
    if settings.get("conversation_mode", "realtime") != "realtime":
        # The Voice Channel uses Think, not a separate Text chat override.
        return text_problem({**settings, "text_llm_provider": ""}, VOICE)
    provider = settings.get("provider", "gemini")
    feature = REALTIME_PROVIDER_FEATURES.get(provider)
    if provider == "gemini" and settings.get("model") in NATIVE_GEMINI:
        feature = "native-realtime"
    if feature and not is_available(feature):
        return off("Install the selected realtime provider.", "models")
    key = {"gemini": "api_key", "openai_live": "openai_api_key"}.get(
        provider, f"{provider}_api_key"
    )
    if not settings.get(key):
        return off("The selected voice provider needs an API key.", "providers")
    if provider == "elevenlabs" and not settings.get("elevenlabs_agent_id"):
        return off("Choose an ElevenLabs voice agent.", VOICE)
    return None


def model_tools(settings: dict, *, voice: bool) -> Permission | None:
    if voice and settings.get("conversation_mode", "realtime") == "realtime":
        return None
    config = settings if voice else llm_settings(settings, "text")
    if not tools_enabled(config, config.get("vc_llm_provider", "anthropic")):
        return off("Tool use is off or unsupported for this model.", VOICE if voice else TEXT)
    return None


def web_problem(settings: dict) -> Permission | None:
    if "web_search" in tool_catalog.disabled_tools(settings):
        return off("Search the web is off in Tools & Skills → Built-in tools.", TOOLS)
    if reason := web_tools.search_unavailable(settings):
        return off(reason, "providers" if not settings.get("openai_api_key") else TOOLS)
    return None


def photos(settings: dict, target: str = TEXT) -> Permission:
    if reason := image_chat_unavailable(settings):
        return off(reason, "profile:text" if settings.get("_text_agent_id") else TEXT)
    return Permission("Allowed", "Photos are enabled. The model must support vision.", target)


def _scheduled(settings: dict, scoped: dict) -> Permission:
    from roomkit_assistant.skill_tasks import model, service
    from roomkit_assistant.skill_tasks.briefing import Criteria as Briefing

    if not service.available():
        return off("Install roomkit-tools with scheduled skill support and restart.", "models")
    selected = model.enabled(scoped)
    if not selected:
        if choices := model.enabled(settings):
            return off(
                f"In Agent tools, choose a scheduled skill from {', '.join(choices)}. "
                "Custom skills need an enabled SKILL.md source.",
                "profile:tools",
                "Skills",
            )
        return off(
            "Enable a supported skill such as news-watch or morning-briefing in "
            "Tools & Skills → Skills. Custom skills need an enabled SKILL.md source.",
            "tools_skills:skills",
        )
    disabled = tool_catalog.disabled_tools(scoped)
    global_off = tool_catalog.disabled_tools(settings)
    allowed = model.grants(scoped)
    unavailable = {
        name: sorted(set(source.skill.metadata.required_tool_names) - set(source.offered))
        for name, source in allowed.local.items()
        if name not in allowed
    }
    if unavailable:
        reason = (
            "Check Autonomy and the required tools for "
            + "; ".join(f"{name} ({', '.join(missing)})" for name, missing in unavailable.items())
            + "."
        )
        if not allowed:
            return off(reason, "profile:tools")
    note = "Available in personal conversations for " + ", ".join(allowed) + "."
    if allowed.local:
        note += " Custom skills can use only approved autonomous operations."
    if unavailable:
        note += " " + reason
    missing = disabled.intersection(web_tools.WEB_TOOL_NAMES)
    if missing and any(n not in allowed and n not in allowed.local for n in selected):
        # Fix global switches first. A profile cannot grant a disabled tool.
        web = " and ".join(entry.label for entry in tool_catalog.CATALOG if entry.name in missing)
        blocked = missing & global_off
        key = next(key for key in web_tools.WEB_TOOL_NAMES if key in (blocked or missing))
        target = TOOLS if blocked else "profile:tools"
        if not allowed:
            hint = f"Enable {web} for web searches."
            if Briefing.skill in selected:
                hint += (
                    " For a briefing without web access, allow Weather and forecasts "
                    "or connect a calendar and allow Daily agenda."
                )
            return off(hint, target, key)
        note += f" Enable {web} for the other searches."
        if "show_card" not in disabled:
            return Permission("Check", note, target, key)
    if "show_card" in disabled:
        target = TOOLS if "show_card" in global_off else "profile:tools"
        return Permission(
            "Check", note + " Enable Assistant cards to approve changes.", target, "show_card"
        )
    if unavailable:
        return Permission("Check", note, "profile:tools")
    if (
        not missing
        and any(n not in allowed.local for n in allowed)
        and (problem := web_problem(scoped))
    ):
        return Permission("Check", note + " " + problem.reason, problem.target, "web_search")
    return Permission("Allowed", note)


def _dependency(key: str, settings: dict, *, live: bool) -> Permission | None:
    if key == "web_search":
        return web_problem(settings)
    if key in file_tools.FILE_TOOL_NAMES:
        if not file_tools.chosen_folders(settings):
            return off("Choose at least one folder in Tools & Skills → Built-in tools.", TOOLS)
        return Permission("Allowed", "Limited to the selected folders that are reachable.", TOOLS)
    if key in agenda_tools.SETTINGS:
        source = settings.get(agenda_tools.SETTINGS[key])
        if not source or source not in agenda_tools.providers(key):
            return off("Choose an available source in Calendar and reminders.", TOOLS)
        return Permission("Allowed", "Access is limited to your selected source.", TOOLS)
    if key == "recall_conversations" and not memory_active(settings):
        return off("Conversation memory is unavailable or switched off.", "privacy")
    if key == "get_desktop_context":
        if not live or settings.get("conversation_mode") != "realtime":
            return Permission("—", "This tool is only offered in Realtime.")
        if not settings.get("desktop_context_enabled"):
            return off("Desktop sharing is off.", TOOLS)
    if key in tool_catalog.NETWORK_TOOL_NAMES and not settings.get("network_tools_enabled"):
        return off("Local network access is off.", TOOLS)
    if key in tool_catalog.PHONE_TOOLS:
        messages = message_backends.enabled_services(
            settings, tool_catalog.disabled_tools(settings)
        )
        if key == "send_message" and not messages:
            return off("Enable sending messages on a personal account.", COMMUNICATIONS)
        if key.startswith("telephony_") and not settings.get("phone_enabled"):
            return off("Allow phone calls and grant the Call tool to this agent.", COMMUNICATIONS)
        return Permission(
            "Check", "Depends on the linked service and call controls.", COMMUNICATIONS
        )
    if key in ("get_home_status", home_control.CONTROL):
        connection = home_sources.connections(settings).get(settings.get(home_sources.SERVER, ""))
        if settings.get(home_sources.PROVIDER) != "hubitat" or not connection:
            return off("Choose an available smart home connection for this agent.", TOOLS)
        if key == home_control.CONTROL and settings.get(home_control.GRANT) != home_control.grant(
            connection
        ):
            return off("Device control is off for this connection.", TOOLS)
    if key == "start_conversation_task":
        if not live or settings.get("conversation_mode") != "voice_channel":
            return Permission("—", "Starting a written task by voice requires Voice Channel.")
        if not settings.get("vc_background") or not memory_active(settings):
            return off("Enable background tasks and conversation memory.", VOICE)
    if key == "generate_image":
        from roomkit_assistant.image_generation import images_requested

        if not images_requested(settings):
            return off("Image generation is off.", "conversation:images")
        return Permission(
            "Check", "The image provider is checked at session start.", "conversation:images"
        )
    if key in {
        "manage_watches",
        "list_notifications",
        "task_progress",
        "steer_task",
        "name_speaker",
    }:
        return Permission("Check", "Depends on the services active in this session.")
    if (
        key == "get_route"
        and settings.get("route_provider") == "graphhopper"
        and not settings.get("graphhopper_api_key")
    ):
        return off("GraphHopper needs an API key in Maps.", TOOLS)
    if (
        key == "get_weather"
        and settings.get("weather_provider") == "openweathermap"
        and not settings.get("openweathermap_api_key")
    ):
        return off("OpenWeatherMap needs an API key in Weather.", TOOLS)
    return None


def desktop(
    settings: dict, agent: AgentProfile, keys: list[str], *, live: bool
) -> dict[str, Permission]:
    builtin = agent.id == CONVERSATION
    scoped = (
        settings if builtin else desktop_profiles.session_settings(settings, agent, typed=not live)
    )
    failure = voice_problem(scoped) if live else text_problem(scoped)
    model = failure or model_tools(scoped, voice=live)
    config = scoped if live else llm_settings(scoped, "text")
    off_tools = tool_catalog.disabled_tools(settings)
    integrations = {i.key for i in desktop_profiles.integrations(scoped)}
    result = {}
    limited = agent.memory.desktop == "session"
    result["recent_context"] = Permission("Allowed", "Uses the current conversation.")
    if limited:
        result["remember"] = off(
            "This profile keeps new messages until the app closes.", "profile:memory"
        )
    elif memory_active(scoped):
        result["remember"] = Permission(
            "Allowed", "Saves new conversations on this device.", "privacy"
        )
    else:
        result["remember"] = off("Conversation saving is unavailable or off.", "privacy")
    if not live:
        result["photos"] = failure or photos(scoped)
        result["messages"] = failure or (
            Permission("Allowed", "Uses this agent’s text model.", "profile:text")
            if agent.text_provider
            else Permission("Allowed", "Uses the Text chat model.", TEXT)
        )
    for key in keys:
        if not live and key in {"end_conversation", "name_speaker"}:
            result[key] = Permission("—", "This action requires a voice session.")
        elif not builtin and key not in agent.tools:
            result[key] = off("This tool is not selected in the agent profile.", "profile:tools")
        elif (
            not builtin
            and agent.permissions.rule(key).conversation == "deny"
            and not key.startswith(("mcp:", "account:"))
        ):
            result[key] = off("Denied in this profile’s Conversation settings.", "profile:tools")
        elif key in off_tools:
            dest = COMMUNICATIONS if key in tool_catalog.PHONE_TOOLS else TOOLS
            result[key] = off("The global tool switch is off.", dest)
        elif limited and key in {"recall_conversations", "start_conversation_task"}:
            result[key] = off(
                "This tool requires saved history for this profile.", "profile:memory"
            )
        elif key == "manage_automations":
            result[key] = model or _scheduled(settings, scoped)
        elif key not in tool_catalog.APP_TOOL_NAMES:
            tab = {
                "account": "accounts",
                "cli": "cli",
                "mcp": "mcp",
                "skill": "skills",
                "acp": "acp",
            }.get(key.partition(":")[0], "tools")
            target = ("integrations:" if tab in {"accounts", "acp"} else "tools_skills:") + tab
            result[key] = (
                (
                    model
                    or Permission(
                        "Check", "Enabled. Availability is checked at session start.", target
                    )
                )
                if key in integrations
                else off("This integration is missing or disabled.", target)
            )
        else:
            result[key] = (
                model
                or _dependency(key, config, live=live)
                or Permission(
                    "Allowed",
                    "Permitted by the agent and global tool settings.",
                    TOOLS if builtin else "profile:tools",
                )
            )
        if result[key].state in {"Allowed", "Check"} and not builtin:
            if key in agent.permissions.operations or (
                key.startswith(("mcp:", "account:")) and key in agent.permissions.rules
            ):
                result[key] = Permission(
                    "Check",
                    "Review the individual tool permissions for this service.",
                    "profile:tools",
                )
            elif agent.permissions.rule(key).conversation == "ask":
                result[key] = Permission(
                    "Check", "Requires confirmation for every call.", "profile:tools"
                )
    return result
