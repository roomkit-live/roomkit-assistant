"""Mirai's model registry and storage operations, owned by Uzu."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

DEFAULT_MODEL = "trymirai/Qwen3.5-0.8B-M"


@dataclass(frozen=True)
class Checkpoint:
    id: str
    revision: str
    size: int
    quantization: str
    installed: bool
    context_window: int | None
    capabilities: frozenset[str]

    @property
    def key(self) -> str:
        return f"mirai://{self.id}@{self.revision}"

    @property
    def detail(self) -> str:
        tags = self.capabilities
        return " · ".join(
            filter(
                None,
                [
                    self.quantization,
                    "Requires tools"
                    if "requires_tools" in tags
                    else "Tool calls"
                    if "tools" in tags
                    else "Text chat",
                    "Vision" if "vision" in tags else "",
                    "Reasoning" if "reasoning" in tags else "",
                    f"{self.context_window:,} tokens max" if self.context_window else "",
                    f"Revision {self.revision[:8]}",
                ],
            )
        )


# A synchronous hint for the composer and settings. The engine always checks
# the selected checkpoint again before use, even after an external cache change.
_capabilities: dict[str, frozenset[str]] = {}


def remember(model: str, tags: Iterable[str]) -> None:
    _capabilities[model] = frozenset(tags)


def capabilities(model: str) -> frozenset[str] | None:
    return _capabilities.get(model or DEFAULT_MODEL)


def cache_directory() -> str | None:
    # Uzu 0.7.12 automatically removes the old layout on opening its storage.
    override = os.environ.get("ROOMKIT_UZU_CACHE")
    root = Path(override).expanduser() if override else Path.home() / ".cache" / "mirai"
    legacy = root / "models" / "mirai"
    if legacy.exists():
        raise ValueError(
            f"Older Uzu models found in {legacy}. Move that folder to a safe location "
            "before opening Mirai. This Uzu version would delete it."
        )
    return str(root) if override else None


@asynccontextmanager
async def _library():
    from roomkit_providers.llm.uzu import Uzu, UzuConfig

    client = Uzu(
        UzuConfig.model_validate(
            {"cache_dir": cache_directory(), "download_missing": False, "persist_kv_cache": False}
        )
    )
    try:
        yield client
    finally:
        await client.close()


async def catalogue() -> tuple[Checkpoint, ...]:
    async with _library() as client, asyncio.timeout(30):
        entries = await client.managed_models()
    result = []
    for entry in entries:
        remember(entry.id, entry.capabilities)
        result.append(
            Checkpoint(
                entry.id,
                entry.revision,
                entry.bytes,
                entry.quantization or "",
                entry.installed,
                entry.context_window,
                frozenset(entry.capabilities),
            )
        )
    return tuple(sorted(result, key=lambda m: (not m.installed, m.size or float("inf"), m.id)))


async def install(model: Checkpoint, progress: Callable[[int, int], None]) -> None:
    async with _library() as client:
        await client.install_model(model.id, model.revision, progress)


async def remove(model: Checkpoint) -> None:
    async with _library() as client:
        await client.remove_model(model.id, model.revision)
