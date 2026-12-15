"""Application-owned voice models survive conversation teardown."""

import inspect
import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Entry:
    key: tuple
    value: Any
    provider: Any


class ModelCache:
    """Keep one model per role. TTS also carries its output sample rate."""

    def __init__(self) -> None:
        self._entries: dict[str, _Entry] = {}

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, role: str, key: tuple) -> Any | None:
        entry = self._entries.get(role)
        return entry.value if entry is not None and entry.key == key else None

    def put(self, role: str, key: tuple, value: Any) -> None:
        provider = value[0] if role == "tts" else value
        previous = self._entries.get(role)
        self._entries[role] = _Entry(key, value, provider)
        # Diarization is built synchronously and has a synchronous close.
        if role == "diarization" and previous is not None and previous.provider is not provider:
            try:
                previous.provider.close()
            except Exception:
                logger.exception("Could not close replaced diarization model")

    def owns(self, role: str, provider: Any) -> bool:
        entry = self._entries.get(role)
        return entry is not None and entry.provider is provider

    async def evict(self, role: str) -> None:
        """Close the old model before loading its replacement."""
        entry = self._entries.pop(role, None)
        if entry is not None:
            try:
                await close_model(entry.provider)
            except Exception:
                logger.exception("Could not close cached %s model", role)

    async def close(self) -> None:
        for role in list(self._entries):
            await self.evict(role)


async def close_model(provider: Any) -> None:
    close = getattr(provider, "close", None)
    if close is not None:
        closing = close()
        if inspect.isawaitable(closing):
            await closing
