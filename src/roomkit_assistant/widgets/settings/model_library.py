"""The local model catalogue, grouped by use, with each kind's own operations."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial

from roomkit_assistant import mlx_runtime, mlx_stt
from roomkit_assistant import model_catalog as catalog
from roomkit_assistant import model_manager as models

Progress = Callable[[int, int], None]
Download = Callable[[Progress], Awaitable[None]]


@dataclass(frozen=True)
class LibraryModel:
    id: str
    name: str
    detail: str
    size: str
    downloaded: Callable[[], bool]
    download: Download
    delete: Callable[[], None] | None
    # Its download stops on Cancel and resumes later (model_jobs.cancel).
    cancellable: bool = False
    unavailable: str = ""


@dataclass(frozen=True)
class ModelGroup:
    key: str
    title: str
    description: str
    models: tuple[LibraryModel, ...]


def wakeword_model() -> LibraryModel:
    return LibraryModel(
        catalog.WAKEWORD_MODEL_ID,
        "Kroko wake word (FR)",
        "Recognize the phrase you type · French",
        catalog.WAKEWORD_MODEL_SIZE,
        catalog.is_wakeword_model_downloaded,
        models.download_wakeword_model,
        catalog.delete_wakeword_model,
    )


def tinyasr_wake_model() -> LibraryModel:
    return LibraryModel(
        catalog.TINYASR_WAKE_MODEL_ID,
        "TinyASR wake word (FR)",
        "Recognize the phrase you type · French · Commercial use allowed",
        catalog.TINYASR_WAKE_MODEL_SIZE,
        partial(catalog.is_wakeword_model_downloaded, "tinyasr"),
        models.download_tinyasr_wake_model,
        partial(catalog.delete_wakeword_model, "tinyasr"),
    )


def mlx_model(model: mlx_stt.Checkpoint, token: Callable[[], str] | None) -> LibraryModel:
    async def download(progress: Progress) -> None:
        await model.download(progress, token=token() if token else "")

    return LibraryModel(
        model.library_id,
        model.name,
        "MLX Audio · Apple silicon · 6-bit · Voice Channel with live previews",
        model.size,
        model.downloaded,
        download,
        model.delete,
        unavailable="" if mlx_runtime.supported() else "Requires a Mac with Apple silicon",
    )


def tts_weight_models(token: Callable[[], str] | None = None) -> tuple[LibraryModel, ...]:
    """Voice models that can be downloaded before the first session."""
    from roomkit_assistant import tts_weights
    from roomkit_assistant.tts.phonon import MODELS

    def row(key: str, name: str, detail: str, size: str) -> LibraryModel:
        async def download(progress: Progress) -> None:
            await tts_weights.download(key, progress, token=token() if token else None)

        return LibraryModel(
            MODELS[key].library_id if key in MODELS else f"tts-weights-{key}",
            name,
            detail,
            size,
            partial(tts_weights.is_downloaded, key),
            download,
            partial(tts_weights.delete, key),
        )

    return (
        *(
            row(
                m.key,
                f"Phonon {m.name}",
                "Text to speech · CPU · "
                + ("Nine built-in voices" if m.built_in_only else "Catalog or Studio voice"),
                m.size,
            )
            for m in MODELS.values()
        ),
        row(
            "vui",
            "Vui",
            "Text to speech · English, NVIDIA GPU · model, codec, four voices",
            "~2.2 GB",
        ),
        row(
            "vui-cloning",
            "Vui voice cloning",
            "The speaker encoder Vui clones your clip with",
            "~2.5 GB",
        ),
        row(
            "pocket",
            "Pocket TTS",
            f"Text to speech · {_pocket_language()} model and voice",
            "~230 MB",
        ),
    )


def _pocket_language() -> str:
    """The saved language's label: Pocket's files follow it (Conversation → Speak)."""
    from roomkit_assistant.tts import pocket
    from roomkit_assistant.tts_weights import pocket_settings

    language = pocket.model_language(pocket_settings())
    return next((label for label, value in pocket.LANGUAGES if value == language), language)


def model_groups(token: Callable[[], str] | None = None) -> tuple[ModelGroup, ...]:
    return (
        ModelGroup(
            "transcription",
            "Transcription",
            "Turn speech into text for local dictation and Voice Channel conversations.",
            tuple(
                LibraryModel(
                    m.id,
                    m.name,
                    f"Speech to text · {m.type}",
                    m.size,
                    partial(models.is_model_downloaded, m.id),
                    partial(models.download_model, m.id),
                    partial(models.delete_model, m.id),
                )
                for m in models.STT_MODELS
            )
            + tuple(mlx_model(m, token) for m in mlx_stt.MODELS.values()),
        ),
        ModelGroup(
            "speech",
            "Speech & voices",
            "Turn replies into speech on this computer for Voice Channel conversations.",
            tts_weight_models(token),
        ),
        ModelGroup(
            "audio",
            "Audio processing",
            "Detect speech, reduce noise and recognize when a speaking turn is complete.",
            (
                *(
                    LibraryModel(
                        m.id,
                        m.name,
                        "Voice activity detection · VAD",
                        m.size,
                        partial(models.is_vad_model_downloaded, m.id),
                        partial(models.download_vad_model, m.id),
                        partial(models.delete_vad_model, m.id),
                    )
                    for m in models.VAD_MODELS
                ),
                LibraryModel(
                    models.GTCRN_MODEL_ID,
                    "GTCRN",
                    "Noise reduction · Voice Channel",
                    models.GTCRN_SIZE,
                    models.is_gtcrn_downloaded,
                    models.download_gtcrn,
                    models.delete_gtcrn,
                ),
                LibraryModel(
                    models.DPDFNET_MODEL_ID,
                    "DPDFNet",
                    "Noise reduction · Voice Channel",
                    models.DPDFNET_SIZE,
                    models.is_dpdfnet_downloaded,
                    models.download_dpdfnet,
                    models.delete_dpdfnet,
                ),
                LibraryModel(
                    models.SMART_TURN_MODEL_ID,
                    "Smart Turn v3.2",
                    "Turn completion · CPU, int8",
                    models.SMART_TURN_SIZE,
                    models.is_smart_turn_downloaded,
                    models.download_smart_turn,
                    models.delete_smart_turn,
                ),
            ),
        ),
        ModelGroup(
            "speakers",
            "Speaker recognition",
            "Tell voices apart in Voice Channel conversations.",
            tuple(
                LibraryModel(
                    m.id,
                    m.name,
                    "Speaker identification",
                    m.size,
                    partial(models.is_speaker_model_downloaded, m.id),
                    partial(models.download_speaker_model, m.id),
                    partial(models.delete_speaker_model, m.id),
                )
                for m in models.SPEAKER_MODELS
            ),
        ),
        ModelGroup(
            "wakeword",
            "Wake word",
            "Start a conversation with the phrase you type in Wake Word.",
            (wakeword_model(), tinyasr_wake_model()),
        ),
    )
