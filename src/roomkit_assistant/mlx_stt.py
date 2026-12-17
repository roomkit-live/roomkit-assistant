"""Pinned MLX speech checkpoints and the Voice Channel recognizer that reads them."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from roomkit_assistant import mlx_runtime
from roomkit_assistant.download_flight import single_flight
from roomkit_assistant.gguf_models import hub_cache, repo_dir
from roomkit_assistant.session_models import built_with

Progress = Callable[[int, int], None]
_SHARED_FILES = {
    "alignment_tokenizer/tokenizer.json": 1_639_617,
    "alignment_tokenizer/tokenizer_config.json": 269,
    "chat_template.jinja": 1_921,
    "generation_config.json": 250,
    "processor_config.json": 1_187,
    "special_tokens_map.json": 4_086,
    "tokenizer.json": 1_816_684,
    "tokenizer_config.json": 4_238,
}


@dataclass(frozen=True)
class Checkpoint:
    id: str
    name: str
    revision: str
    weight_bytes: int
    index_bytes: int
    config_bytes: int

    @property
    def repo(self) -> str:
        return f"mlx-community/{self.id}"

    @property
    def library_id(self) -> str:
        return "mlx-" + self.id.replace(".", "-")

    @property
    def directory(self) -> Path:
        return repo_dir(self.repo) / "snapshots" / self.revision

    @property
    def files(self) -> dict[str, int]:
        return {
            **_SHARED_FILES,
            "config.json": self.config_bytes,
            "model.safetensors.index.json": self.index_bytes,
            "model.safetensors": self.weight_bytes,
        }

    @property
    def size(self) -> str:
        total = sum(self.files.values())
        return f"{total / 1e9:.1f} GB" if total >= 1e9 else f"{total / 1e6:.0f} MB"

    def downloaded(self) -> bool:
        directory = self.directory
        try:
            return all(
                (directory / name).stat().st_size == size for name, size in self.files.items()
            )
        except OSError:
            return False

    async def download(self, progress: Progress, *, token: str = "") -> None:
        if not mlx_runtime.supported():
            raise ValueError("MLX Audio needs a Mac running on Apple silicon.")
        try:
            await asyncio.to_thread(_fetch, self, token.strip(), progress)
        except ImportError:
            raise ValueError(
                "Install the Hugging Face Hub client with the MLX Audio extra."
            ) from None

    def delete(self) -> None:
        """Keep blobs still used by a different revision in the shared Hub cache."""
        try:
            from huggingface_hub import scan_cache_dir
        except ImportError:
            raise OSError("Install huggingface-hub to manage the shared model cache.") from None

        cache = scan_cache_dir(hub_cache())
        if any(
            repo.repo_id == self.repo and rev.commit_hash == self.revision
            for repo in cache.repos
            for rev in repo.revisions
        ):
            cache.delete_revisions(self.revision).execute()
        if self.downloaded():
            raise OSError("The Hugging Face cache could not remove this revision.")


NANO = Checkpoint(
    "cohere-transcribe-2.0-nano-6bit",
    "Cohere Transcribe 2.0 Nano",
    "bcfe9cf6e6e81ee292267957db51aca8709ed5f6",
    464_944_930,
    121_012,
    2_422,
)
LARGE = Checkpoint(
    "cohere-transcribe-2.0-6bit",
    "Cohere Transcribe 2.0 2B",
    "5084d9c8cb806833dbd92568fb333dfb12a4c49a",
    2_095_739_688,
    238_569,
    2_424,
)
MODELS = {m.id: m for m in (NANO, LARGE)}


@single_flight
def _fetch(model: Checkpoint, token: str, progress: Progress) -> None:
    from huggingface_hub import hf_hub_download
    from huggingface_hub.utils import tqdm

    total = sum(model.files.values())
    done = reported = 0

    class Meter(tqdm):  # type: ignore[misc]
        # A GUI process has no TTY. The Hub disables display() in that case,
        # but still reports bytes to update(), including Xet transfers.
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs["disable"] = True
            super().__init__(*args, **kwargs)
            self.received = int(kwargs.get("initial") or 0)

        def update(self, n: int | float = 1) -> None:
            nonlocal reported
            self.received += int(n)
            current = min(total, done + self.received)
            if current - reported >= total // 200:
                reported = current
                progress(current, total)

    progress(0, total)
    for name, size in model.files.items():
        path = model.directory / name
        if not path.is_file() or path.stat().st_size != size:
            hf_hub_download(
                model.repo,
                name,
                revision=model.revision,
                cache_dir=hub_cache(),
                token=token or None,
                tqdm_class=Meter,
                force_download=path.exists(),
            )
        if path.stat().st_size != size:
            raise ValueError(f"Incomplete {model.name} download. Retry in Models & components.")
        done += size
        progress(done, total)


@dataclass(frozen=True)
class Recognition:
    model: str
    language: str
    wrap_previews: bool


def selection(settings: dict) -> tuple[Checkpoint, Path, Recognition]:
    model = MODELS.get(settings.get("vc_mlx_model") or NANO.id)
    if model is None or not model.downloaded():
        raise ValueError(
            "Download the selected Cohere model in Models & components → Transcription, "
            "then select it in Conversation → Listen."
        )
    python = mlx_runtime.interpreter()
    if python is None:
        raise ValueError("Install MLX Audio in Models & components → Components.")
    language = str(settings.get("stt_language") or "auto").strip().lower()
    if language.replace("_", "-").split("-")[0] not in {
        "auto",
        "multi",
        "ar",
        "de",
        "el",
        "en",
        "es",
        "fr",
        "it",
        "ja",
        "ko",
        "nl",
        "pl",
        "pt",
        "vi",
        "zh",
    }:
        raise ValueError("Cohere does not support this language. Choose Auto-detect in General.")
    from roomkit_assistant.vc_stt import supports_stt_modes

    # Current channels choose a mode per session. Toggling it must not evict
    # the warmed model. Only older versions keep a wrapper in the cache.
    wrap = not supports_stt_modes() and settings.get("vc_stt_previews", True)
    return model, python, Recognition(model.name, language, wrap)


def build(model: Checkpoint, python: Path, config: Recognition) -> Any:
    # Imported only after the feature probes have passed.
    from roomkit_providers.stt.mlx_audio import MLXAudioSTTProvider

    stt = MLXAudioSTTProvider(model.directory, python, language=config.language)
    if config.wrap_previews:
        # Compatibility with the first adapter release, before VoiceChannel chose it.
        from roomkit.voice.stt import StreamingSTTAdapter

        return built_with(StreamingSTTAdapter(stt), config)
    return built_with(stt, config)
