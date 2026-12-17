"""TTS provider factory with lazy-loading registry."""

from __future__ import annotations

import importlib
import os
from typing import Any

from roomkit_assistant.features import TTS_PROVIDER_FEATURES, require

_REGISTRY: dict[str, str] = {
    "qwen3": "roomkit_assistant.tts.qwen3",
    "gradium": "roomkit_assistant.tts.gradium",
    "elevenlabs": "roomkit_assistant.tts.elevenlabs",
    "pocket": "roomkit_assistant.tts.pocket",
    "phonon": "roomkit_assistant.tts.phonon",
    "vui": "roomkit_assistant.tts.vui",
    "azure": "roomkit_assistant.tts.azure",
    "gemini": "roomkit_assistant.tts.gemini",
}

# Local models, expensive to load: the engine keeps the last one built for
# the next session while nothing it was built from changes.  Cloud TTS is a
# connection, closed with its session.
_CACHED: frozenset[str] = frozenset({"qwen3", "pocket", "phonon", "vui"})


async def prepare_tts(name: str, settings: dict) -> None:
    """Let a local factory fetch missing files before it builds a provider."""
    module_path = _REGISTRY.get(name)
    if module_path is not None:
        prepare = getattr(importlib.import_module(module_path), "prepare", None)
        if prepare is not None:
            await prepare(settings)


def create_tts_provider(name: str, settings: dict) -> tuple[Any, int]:
    """Create a TTS provider by name. Returns (provider, sample_rate)."""
    module_path = _REGISTRY.get(name)
    if module_path is None:
        raise ValueError(f"Unknown TTS provider: {name!r}")
    feature = TTS_PROVIDER_FEATURES.get(name)
    if feature is not None:
        require(feature)
    module = importlib.import_module(module_path)
    result: tuple[Any, int] = module.create(settings)
    return result


def supports_tts_modes() -> bool:
    """Older RoomKit builds choose delivery internally."""
    import roomkit.voice.tts as tts

    return hasattr(tts, "TTSMode")


def uses_tts_preference(provider: str) -> bool:
    """ElevenLabs has its own socket switch. Vui, Gemini and Azure take whole replies."""
    return provider not in {"elevenlabs", "vui", "gemini", "azure"}


def synthesis_options(settings: dict, tts: Any) -> dict[str, Any]:
    """Keep RoomKit's automatic selection unless the user wants the full reply."""
    if tts is None or not uses_tts_preference(settings.get("vc_tts_provider", "")):
        return {}
    if not settings.get("vc_tts_streaming", True) and supports_tts_modes():
        return {"tts_mode": "batch"}
    return {}


def is_cached_tts(name: str) -> bool:
    """Whether the engine keeps this provider's TTS across sessions."""
    return name in _CACHED


def tts_cache_fields(name: str, settings: dict) -> tuple:
    """What a provider's TTS is built from beyond the engine's own cache key.

    A factory module may define ``cache_fields(settings)``; its settings then
    rebuild a cached instance when they change.
    """
    module_path = _REGISTRY.get(name)
    if module_path is None:
        return ()
    fields = getattr(importlib.import_module(module_path), "cache_fields", None)
    return tuple(fields(settings)) if fields is not None else ()


# Built from a reference recording of the voice to clone (tts/qwen3.py)
# rather than from a model id alone.
_VOICE_CLONING_TTS = frozenset({"qwen3"})


def tts_cache_key(settings: dict, provider: str, device: str) -> tuple:
    """Everything a cached TTS was built from, so a change rebuilds it.

    A voice-cloning TTS speaks with the reference it was built from: its key
    carries the reference file — path and modification time, so a recording
    replaced in place counts — and its transcript.
    """
    key: tuple = ("tts", provider, device, *tts_cache_fields(provider, settings))
    if provider not in _VOICE_CLONING_TTS:
        return key
    ref_audio = settings.get("vc_tts_ref_audio", "")
    try:
        ref_mtime: int | None = os.stat(ref_audio).st_mtime_ns if ref_audio else None
    except OSError:
        ref_mtime = None
    return (*key, ref_audio, ref_mtime, settings.get("vc_tts_ref_text", ""))


def tts_prompt_note(name: str, settings: dict) -> str:
    """What the session's prompt must tell the model about this TTS, "" for most.

    A factory module may define ``prompt_note(settings)``: Vui, which reads
    English only, asks for replies in English.
    """
    module_path = _REGISTRY.get(name)
    if module_path is None:
        return ""
    note = getattr(importlib.import_module(module_path), "prompt_note", None)
    return note(settings) if note is not None else ""
