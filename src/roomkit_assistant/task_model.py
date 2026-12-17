"""Model choice for manual tasks and automations, independent of voice delegation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from roomkit_assistant.providers import LLM_PROVIDERS, LLM_ROLES, MODEL_FIELDS, has_own_llm
from roomkit_assistant.settings import load_setting


def task_role(settings: dict[str, Any]) -> str:
    for role in ("task", "text"):
        if has_own_llm(settings, role):
            return role
    return "conversation"


def model_label(settings: dict[str, Any] | None = None) -> str:
    """Preview the choice without reading credentials or opening a provider."""
    read = load_setting if settings is None else settings.get
    choices = {
        key: read(key) for key in ("task_llm_provider", "text_llm_provider", "vc_llm_provider")
    }
    key, prefix = LLM_ROLES[task_role(choices)]
    provider = choices[key]
    if provider not in MODEL_FIELDS:
        return "Choose a model in Settings → Conversation → Tasks"
    field = f"{provider}_model"
    model = read(prefix + field) or read("vc_" + field)
    return provider_model_label(provider, model)


def provider_model_label(provider: str, model: str | None) -> str:
    """Use the same defaults and short local filenames in tasks and profiles."""
    if provider == "uzu":
        from roomkit_assistant.mirai_models import DEFAULT_MODEL as UZU_DEFAULT

        model = model or UZU_DEFAULT
    if provider == "llamacpp":
        from roomkit_assistant.providers.llamacpp import DEFAULT_MODEL

        model = Path(model or DEFAULT_MODEL).name
    label = next(title for title, name in LLM_PROVIDERS if name == provider)
    return f"{label} · {model}" if model else f"{label} · No model selected"
