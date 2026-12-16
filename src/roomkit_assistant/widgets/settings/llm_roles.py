"""Role labels and inheritance shared by the local model library's two sources."""

from __future__ import annotations

from roomkit_assistant import gguf_models as hub
from roomkit_assistant import mirai_models as mirai
from roomkit_assistant.providers import LLM_ROLES, has_own_llm, llm_settings
from roomkit_assistant.providers.llamacpp import DEFAULT_MODEL
from roomkit_assistant.task_model import task_role

ROLES = {
    "text": "Text chat",
    "conversation": "Voice Channel",
    "task": "Written tasks and automations",
    "background": "Voice delegation",
}


def _source(settings: dict, role: str) -> str:
    if role == "task":
        return task_role(settings)
    return role if has_own_llm(settings, role) else "conversation"


def destinations(settings: dict, provider: str) -> dict[str, str]:
    """Show other roles that would follow a change before it is made."""
    result = {}
    for role, title in ROLES.items():
        updated = {**settings, LLM_ROLES[role][0]: provider}
        inherited = [
            name
            for other, name in ROLES.items()
            if other != role
            and (other != "background" or settings.get("vc_background"))
            and _source(updated, other) == role
        ]
        result[role] = title + ("  ·  also " + ", ".join(inherited) if inherited else "")
    return result


def assignments(settings: dict) -> dict[tuple[str, str], list[str]]:
    """Index by exact file or Mirai id, resolving at most one cache lookup per role."""
    result: dict[tuple[str, str], list[str]] = {}
    for role, title in ROLES.items():
        if role == "background" and not settings.get("vc_background"):
            continue
        choice = llm_settings(settings, _source(settings, role))
        provider = choice.get("vc_llm_provider")
        if provider == "uzu":
            value = choice.get("vc_uzu_model") or mirai.DEFAULT_MODEL
        elif provider == "llamacpp":
            value = choice.get("vc_llamacpp_model") or DEFAULT_MODEL
            if found := hub.cached(value):
                value = str(found.path)
        else:
            continue
        result.setdefault((provider, value), []).append(title)
    return result
