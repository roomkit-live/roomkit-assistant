"""Gradium Phonon on the CPU, using the shared Rust provider where available."""

from __future__ import annotations

import asyncio
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from roomkit_assistant.features import native_phonon
from roomkit_assistant.gguf_models import hub_cache, repo_dir
from roomkit_assistant.session_models import built_with

# Names and embedded IDs from the pinned gradium/phonon-4.5m-en-9voices
# checkpoint. Passing a name to ptts would require a separate catalog download.
BUILTIN_VOICES = {
    "Tilly": "4rdlkbxRv4m3UQTW.ba7a5a45@300",
    "Reuben": "CF0NgaMwHMMrHZn0.ba7a5a45@300",
    "Sterling": "6MFfc37kq0sBjBjy.ba7a5a45@300",
    "Russell": "_6Aslh2DxfmnRLmP.ba7a5a45@300",
    "Toby": "dME3IWyZBvmh1n1q.ba7a5a45@300",
    "Harper": "4SZHfMpw-p46Ywgs.ba7a5a45@300",
    "Marlowe": "Bla6SbVMczYnOhfK.ba7a5a45@300",
    "Brooklyn": "D6COLz20Hw7uh3UK.ba7a5a45@300",
    "Freya": "GgfEkEJtxZR7gnpy.ba7a5a45@300",
}


@dataclass(frozen=True)
class Model:
    key: str
    name: str
    language: str
    size: str
    revision: str

    @property
    def repo(self) -> str:
        return f"gradium/{self.key}"

    @property
    def library_id(self) -> str:
        # Settings search separates a path's widgets with dots.
        return "tts-weights-" + self.key.replace(".", "-")

    @property
    def directory(self) -> Path:
        return repo_dir(self.repo) / "snapshots" / self.revision

    @property
    def built_in_only(self) -> bool:
        return self.key == "phonon-4.5m-en-9voices"

    @property
    def gated(self) -> bool:
        return self.key != "phonon-31m-en"

    @property
    def files(self) -> tuple[str, ...]:
        files = ("config.json", "tokenizer.json", "model.q8.gguf")
        return files if self.built_in_only else (*files, "default-voice.safetensors")


# The same revision for the library and for live sessions. The public 31M
# revision matches ptts 0.9's default, which has no refs/main in the cache.
MODELS = {
    m.key: m
    for m in (
        Model(
            "phonon-40m-fr",
            "40M · French",
            "fr",
            "74.6 MB",
            "313e09abe39ebe470160d58b6e9adfd59a0f3e6a",
        ),
        Model(
            "phonon-13.3m-en",
            "13M · English",
            "en",
            "22.1 MB",
            "69ad221909af44d07c33103d381fa853b632d3d7",
        ),
        Model(
            "phonon-6.8m-en",
            "6.8M · English",
            "en",
            "14.6 MB",
            "eaeeb489e98d5e6f22cff7cfd5c6d47ca3589b7f",
        ),
        Model(
            "phonon-4.5m-en-9voices",
            "4.5M · English",
            "en",
            "11.5 MB",
            "36894c6cb669fb9ee6cd6c733a019f0263dd7962",
        ),
        Model(
            "phonon-31m-en",
            "31M · English",
            "en",
            "64.5 MB",
            "92741c5b07d085ff840e26fea8ce43110b87852f",
        ),
    )
}


def default_model(settings: dict) -> str:
    lang = (settings.get("stt_language") or "").lower().split("-")[0]
    french = lang == "fr" or (not lang and settings.get("vc_stt_model") == "kroko-streaming-fr")
    return "phonon-40m-fr" if french else "phonon-31m-en"


def selected(settings: dict) -> Model:
    key = settings.get("vc_phonon_model") or default_model(settings)
    if key not in MODELS:
        raise ValueError("Choose a supported Phonon model in Conversation → Speak.")
    return MODELS[key]


def _voice(settings: dict) -> tuple[str | None, Path | None]:
    value = (settings.get("vc_phonon_voice") or "").strip()
    if not value:
        return None, None
    if selected(settings).built_in_only:
        if value not in BUILTIN_VOICES:
            raise ValueError("Phonon 4.5M accepts only its nine built-in voices.")
        return BUILTIN_VOICES[value], None
    if value.lower().endswith(".safetensors") or "/" in value or "\\" in value:
        path = Path(value).expanduser()
        if path.suffix.lower() != ".safetensors" or not path.is_file():
            raise ValueError("Choose an existing Phonon .safetensors voice from Gradium Studio.")
        return "custom", path
    return value, None


def cache_fields(settings: dict) -> tuple:
    voice, path = _voice(settings)
    return (selected(settings).directory, voice, path, path.stat().st_mtime_ns if path else None)


def prompt_note(settings: dict) -> str:
    language = "French" if selected(settings).language == "fr" else "English"
    return f"Your voice speaks {language} only. Always answer in {language}."


# Match ptts 0.9.0. The Rust runtime only opens local files.
_CATALOG = "gradium/phonon-voices"
_REVISION = "48cc4f312168a83651a71485b58640f09ad4bc36"


def _fold(name: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", name.casefold()) if not unicodedata.combining(c)
    )


def _prepare_voice(voice: str, token: str) -> None:
    """Cache the pinned index and only the chosen voice, outside the UI thread."""
    from huggingface_hub import hf_hub_download

    def fetch(filename: str) -> Path:
        local = repo_dir(_CATALOG) / "snapshots" / _REVISION / filename
        if local.is_file():
            return local
        return Path(
            hf_hub_download(
                _CATALOG,
                filename,
                revision=_REVISION,
                cache_dir=hub_cache(),
                token=token.strip() or None,
            )
        )

    query = _fold(voice)
    with fetch("voices.jsonl").open(encoding="utf-8") as catalog:
        for line in catalog:
            if not line.strip():
                continue
            entry = json.loads(line)
            if entry.get("voice_id") == voice or _fold(entry["name"]) == query:
                filename = entry["filename"]
                if not re.fullmatch(r"voices/[A-Za-z0-9_-]+[.]safetensors", filename):
                    raise ValueError("Invalid Phonon catalog filename.")
                fetch(filename)
                return
    raise ValueError(f"Unknown Phonon voice {voice!r}. Choose a catalog voice or a Studio file.")


async def prepare(settings: dict) -> None:
    """Fetch missing weights with the app's token, never putting it in the environment."""
    from roomkit_assistant import tts_weights
    from roomkit_assistant.features import require

    require("phonon")
    model = selected(settings)
    voice, path = _voice(settings)
    token = settings.get("huggingface_token") or ""
    if not tts_weights.is_downloaded(model.key):
        await tts_weights.download(model.key, token=token)
    if voice and not path and not model.built_in_only and native_phonon():
        await asyncio.to_thread(_prepare_voice, voice, token)


@cache
def _configure_cpu() -> None:
    # ptts sizes one process-wide pool before the first load. Leave cores
    # for recognition and the LLM instead of claiming the entire machine.
    if native_phonon():
        os.environ.setdefault("RAYON_NUM_THREADS", "2")
    else:
        import ptts

        ptts.set_num_threads(2)


def create(settings: dict) -> tuple[Any, int]:
    """Load the local snapshot prepared by the library or the first session."""
    from roomkit.voice.tts import PhononTTSConfig
    from roomkit.voice.tts.phonon import SAMPLE_RATE

    model = selected(settings)
    voice, path = _voice(settings)
    _configure_cpu()
    config = PhononTTSConfig(
        model=str(model.directory),
        language=model.language,
        voice=voice,
        voices={"custom": str(path)} if path else {},
    )
    if native_phonon():
        from roomkit_providers.tts.phonon import PhononTTSProvider as NativePhonon

        return built_with(NativePhonon(config), config), SAMPLE_RATE
    from roomkit.voice.tts import PhononTTSProvider

    return built_with(PhononTTSProvider(config), config), SAMPLE_RATE
