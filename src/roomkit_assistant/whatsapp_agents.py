"""Apply an agent only after WhatsApp has authorized a chat or caller."""

from __future__ import annotations

from roomkit_assistant.agent_profiles import CONVERSATION, VOICE_KEYS, AgentLibrary, AgentProfile
from roomkit_assistant.constants import ATTITUDE_PRESETS
from roomkit_assistant.whatsapp_access import OwnerChat, PrivateChat

MISSING = "WhatsApp replies paused for a missing agent. Choose a profile in WhatsApp settings."


class UnavailableError(ValueError):
    """An explicit selection must never fall back to broader permissions."""


def profiles(raw: object) -> dict[str, AgentProfile]:
    try:
        result = AgentLibrary.read(raw).by_id()
    except ValueError:
        return {}
    result.pop(CONVERSATION)
    return result


def selected(settings: dict, key: str) -> AgentProfile:
    agent = profiles(settings.get("agent_profiles", "")).get(key)
    if agent is None:
        raise UnavailableError(MISSING)
    return agent


def public_prompt(agent: AgentProfile) -> str:
    # Custom personalities can contain personal instructions. Only ship a stock preset.
    preset = dict(ATTITUDE_PRESETS).get(agent.personality, "")
    return "\n".join(part for part in (preset, agent.whatsapp_instructions.strip()) if part)


def effective_chat[Chat: PrivateChat](agent: AgentProfile, chat: Chat) -> Chat:
    """Apply the same limits to an authorized chat and its settings preview."""
    return chat.model_copy(
        update={
            "name": agent.display_name.strip() or agent.name,
            "web_search": chat.web_search and "web_search" in agent.tools,
            "call_text": chat.call_text if agent.whatsapp_call_text else "off",
        }
    )


def call_overrides(agent: AgentProfile) -> dict:
    if not agent.provider:
        return {}
    model, voice = VOICE_KEYS[agent.provider]
    return {
        "conversation_mode": "realtime",
        "provider": agent.provider,
        model: agent.model,
        voice: agent.voice,
    }


def private[Chat: PrivateChat](
    settings: dict, chat: Chat, *, call: bool = False
) -> tuple[dict, Chat]:
    """Keep local consent authoritative. Never install a desktop tool or call mission."""
    if not chat.agent_id:
        return settings, chat
    agent = selected(settings, chat.agent_id)
    effective = effective_chat(agent, chat)
    scoped = settings.copy()
    if isinstance(chat, OwnerChat):
        scoped["system_prompt"] = agent.instructions
        scoped["selected_attitude"] = agent.personality
    else:
        scoped["whatsapp_public_prompt"] = public_prompt(agent)
    if call:
        scoped.update(call_overrides(agent))
    else:
        scoped = agent.text_settings(scoped)
    return scoped, effective
