"""Embedded Uzu. Keep the weights shared while independent roles use them."""

from __future__ import annotations

from typing import Any

from roomkit_assistant import mirai_models

# App providers are acquired and released on the app's asyncio loop. Uzu
# isolates parallel requests, and reuses a session only for a matching room.
_active: dict[tuple[str, int | None, str | None], Any] = {}


def create(settings: dict) -> Any:
    from roomkit_providers.llm.uzu import Uzu, UzuConfig

    cache_dir = mirai_models.cache_directory()
    model = str(settings.get("vc_uzu_model") or "").strip() or mirai_models.DEFAULT_MODEL
    raw = str(settings.get("vc_uzu_context") or "").strip()
    if raw and (not raw.isdecimal() or not 0 < int(raw) < 2**32):
        raise ValueError("Choose a positive Uzu context size or leave it blank for automatic.")
    context = int(raw) if raw else None
    key = (model, context, cache_dir)
    if held := _active.get(key):
        held.users += 1
        return held

    class _SharedUzu(Uzu):
        users = 1

        async def close(self) -> None:
            if _active.get(key) is self:
                self.users -= 1
                if not self.users:
                    del _active[key]
                    await super().close()

    provider = _SharedUzu(
        UzuConfig.model_validate(
            {
                "cache_dir": cache_dir,
                "model": model,
                "context_window": context,
                "download_missing": False,
                "persist_kv_cache": False,
            }
        )
    )
    _active[key] = provider
    return provider


def in_use(model: str) -> bool:
    return any(name == model for name, _, _ in _active)
