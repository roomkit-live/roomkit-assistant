"""Optional-feature registry: what this install can do, and how to complete it.

roomkit assistant ships a small core and pulls its backends in through extras
(``pip install 'roomkit-assistant[gemini]'``).  Every feature the UI offers but an
install may not carry is declared here once, so a missing backend surfaces as
the command that fixes it rather than as a bare ``ImportError`` — or, worse, a
log line nobody reads.

The extras named here must match ``[project.optional-dependencies]`` in
``pyproject.toml``; :func:`test_features` in ``tests/test_features.py`` keeps
the two in sync.

Call sites use :func:`require` (raises with an actionable message) or
:func:`unavailable_reason` (returns it, for greying a widget out).
``roomkit-assistant --doctor`` runs :func:`print_report`.
"""

from __future__ import annotations

import importlib.util
import platform
import sys
from dataclasses import dataclass
from functools import cache
from typing import TextIO

from roomkit_assistant import mlx_runtime

DISTRIBUTION = "roomkit-assistant"

# Extras that cannot share an environment: qwen-tts pins transformers==4.57.3
# and Smart Turn needs >=5.5.  Mirrors `[tool.uv].conflicts` in pyproject.toml
# — suggesting both in one command would hand the user a resolution failure.
EXCLUSIVE_EXTRAS = frozenset({"qwen3-tts", "smart-turn"})


class FeatureUnavailableError(RuntimeError):
    """A backend the user selected is not installed.

    The message is written for the user, not the log: it names the feature and
    the command that installs it.  It is an expected state, not a fault: a
    session start that meets one says so in the chat without a traceback.
    ``feature`` is the key in :data:`FEATURES`, for whatever offers to install it.
    """

    def __init__(self, message: str, feature: str = "") -> None:
        super().__init__(message)
        self.feature = feature


@dataclass(frozen=True)
class Feature:
    """A capability an install may or may not carry."""

    extra: str
    """Name of the ``[project.optional-dependencies]`` group that provides it."""

    label: str
    """Human name, shown in error messages and the doctor report."""

    probes: tuple[str, ...]
    """Modules that must all be importable for the feature to work."""

    python_below: tuple[int, int] | None = None
    """First Python version the feature's packages do not install on, if any."""

    def python_refused(self) -> str | None:
        """Why this Python cannot run the feature, as a predicate ("needs Python
        older than 3.13; …"), or ``None`` when it can."""
        if self.python_below is None or sys.version_info[:2] < self.python_below:
            return None
        major, minor = self.python_below
        return (
            f"needs Python older than {major}.{minor}; this install runs "
            f"Python {sys.version_info.major}.{sys.version_info.minor}."
        )


FEATURES: dict[str, Feature] = {
    "sip": Feature(
        "sip", "SIP phone calls", ("aiosipua", "aiortp", "G722", "roomkit_tools.roomkit_telephony")
    ),
    "anthropic": Feature("anthropic", "Anthropic (Claude)", ("anthropic",)),
    # Probe what the code path imports, not what the extra installs.  The
    # realtime providers speak the wire protocol over a raw websocket and never
    # touch the vendor SDK — requiring it would block a session that works.
    # The openai SDK also backs the "Local (vLLM / Ollama)" provider.
    "openai": Feature("openai", "OpenAI (LLM, vLLM / Ollama)", ("openai",)),
    "openai-realtime": Feature("openai", "OpenAI Realtime and xAI Grok", ("websockets",)),
    # Sign in with ChatGPT: roomkit's OpenAI provider on the Responses API, with
    # roomkit-auth's account and tokens.
    "chatgpt": Feature("openai", "ChatGPT sign-in", ("openai", "roomkit_auth")),
    "gemini": Feature("gemini", "Google Gemini", ("google.genai",)),
    "native-realtime": Feature(
        "native-realtime",
        "Gemini Live 1, Duplex 1 and Fish Audio",
        ("roomkit_providers.realtime.gemini", "roomkit_providers.realtime.fish_audio"),
    ),
    "deepgram": Feature("deepgram", "Deepgram transcription", ("deepgram",)),
    "deepgram-agent": Feature("deepgram", "Deepgram Voice Agent", ("websockets",)),
    "elevenlabs": Feature("elevenlabs", "ElevenLabs", ("elevenlabs",)),
    "gradium": Feature("gradium", "Gradium", ("gradium",)),
    "local-voice": Feature(
        "local-voice",
        "Local speech (STT, VAD, speaker diarization)",
        ("sherpa_onnx",),
    ),
    "mlx-audio": Feature(
        "mlx-audio", "MLX Audio speech recognition", (*mlx_runtime.BRIDGE, "huggingface_hub")
    ),
    "qwen3-tts": Feature("qwen3-tts", "Qwen3-TTS voice cloning", ("qwen_tts",)),
    "dictation": Feature("dictation", "Global-hotkey dictation", ("pynput", "sherpa_onnx")),
    # The global shortcuts alone (dictation's, the conversation's): pynput, and
    # on macOS the AppKit it pulls in.  Local dictation also needs sherpa-onnx.
    "hotkey": Feature("dictation", "Global hotkey support", ("pynput",)),
    "wakeword": Feature("wakeword", "Wake word detection", ("sherpa_onnx",)),
    "wakeword-tinyasr": Feature(
        "wakeword", "TinyASR wake word detection", ("roomkit_providers.pipeline.wake.tinyasr",)
    ),
    "mcp-apps": Feature(
        "mcp-apps",
        "MCP Apps, notification sounds and audio preview",
        ("PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel", "PySide6.QtMultimedia"),
    ),
    "camera": Feature(
        "camera", "Camera photos", ("PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets")
    ),
    "telemetry": Feature(
        "telemetry",
        "OpenTelemetry export",
        ("opentelemetry.sdk", "opentelemetry.exporter.otlp"),
    ),
    # roomkit talks to llama-server over the OpenAI API (openai SDK) and
    # downloads the pinned build with httpx2; the binary itself is fetched at
    # first use, not installed.
    "uzu": Feature("uzu", "Uzu local LLM (Mirai)", ("roomkit_providers.llm.uzu",)),
    "llamacpp": Feature("llamacpp", "llama.cpp local LLM (GGUF)", ("openai", "httpx2")),
    "phonon": Feature("phonon", "Phonon (local, CPU)", ("ptts", "huggingface_hub")),
    # roomkit loads the model through both, at warmup.
    "pocket-tts": Feature(
        "pocket-tts", "Pocket TTS (local, voice cloning)", ("pocket_tts", "torch")
    ),
    # roomkit imports vui-tts and torch when the model loads, at warmup.
    "vui": Feature("vui", "Vui (local, English, NVIDIA GPU)", ("vui", "torch"), (3, 13)),
    # One extra, two code paths with different needs: MAI-Transcribe streams
    # over a websocket, Azure Speech TTS posts SSML with httpx2 (a core dep).
    "azure-stt": Feature("azure-speech", "Azure MAI-Transcribe", ("websockets",)),
    "azure-tts": Feature("azure-speech", "Azure Speech TTS (MAI-Voice)", ("httpx2",)),
    # The Voice Channel streams to Muse over a websocket; httpx2 (a core dep)
    # serves only its one-clip REST endpoint, which the app does not use.
    "meta-stt": Feature("meta-stt", "Meta Muse Voice Transcribe", ("websockets",)),
    # SmartTurnDetector imports numpy and onnxruntime when built, and
    # transformers (WhisperFeatureExtractor) when it loads the model.
    "smart-turn": Feature(
        "smart-turn", "Smart Turn detector", ("numpy", "onnxruntime", "transformers")
    ),
    "typesafe": Feature("typesafe", "TypeSafe Jev classifier", ("typesafe_sdk",)),
}

# Provider ids as stored in QSettings → feature key.  A provider absent from a
# map needs nothing beyond the core.
AI_PROVIDER_FEATURES: dict[str, str] = {
    "anthropic": "anthropic",
    "openai": "openai",
    "chatgpt": "chatgpt",
    "gemini": "gemini",
    "local": "openai",
    "uzu": "uzu",
    "llamacpp": "llamacpp",
}

# Image generation (image_generation.py): xAI and Meta draw through the
# OpenAI SDK, as roomkit's own extras for them install it.
IMAGE_PROVIDER_FEATURES: dict[str, str] = {
    "openai": "openai",
    "gemini": "gemini",
    "xai": "openai",
    "meta": "openai",
}

STT_PROVIDER_FEATURES: dict[str, str] = {
    "mlx_audio": "mlx-audio",
    "local": "local-voice",
    "gradium": "gradium",
    "deepgram": "deepgram",
    "azure_mai": "azure-stt",
    "meta": "meta-stt",
    "gemini": "gemini",
}

TTS_PROVIDER_FEATURES: dict[str, str] = {
    "qwen3": "qwen3-tts",
    "gradium": "gradium",
    "elevenlabs": "elevenlabs",
    "pocket": "pocket-tts",
    "phonon": "phonon",
    "vui": "vui",
    "azure": "azure-tts",
    "gemini": "gemini",
}

REALTIME_PROVIDER_FEATURES: dict[str, str] = {
    "gemini": "gemini",
    "openai": "openai-realtime",
    "deepgram": "deepgram-agent",
    "elevenlabs": "elevenlabs",
    "xai": "openai-realtime",
    "fish_audio": "native-realtime",
    # GPT-Live rides the same websocket transport; tiktoken (in the extra)
    # only sizes context appends, and roomkit falls back to bytes without it.
    "openai_live": "openai-realtime",
}

# Voice-channel speak policies (vc_speak_policy) → the classifier's feature
# key.  "llm" asks the conversation model, which the session already needs.
SPEAK_POLICY_FEATURES: dict[str, str] = {
    "openai": "openai",
    "jev": "typesafe",
}

# What recognizes the wake phrase (wakeword_engine) → feature key.
WAKE_ENGINE_FEATURES: dict[str, str] = {
    "kroko": "wakeword",
    "tinyasr": "wakeword-tinyasr",
}

# Voice-channel turn detectors (vc_turn_detector) → feature key.
TURN_DETECTOR_FEATURES: dict[str, str] = {
    "smart-turn": "smart-turn",
}


@cache
def _module_present(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, AttributeError, ValueError, OSError):
        # Parent package missing, or a namespace stub with no __path__.
        return False


def native_phonon() -> bool:
    """The Rust extension includes Phonon from roomkit-providers 0.1.0a2."""
    return _module_present("roomkit_providers.tts.phonon")


@cache
def uzu_unsupported() -> str | None:
    """Distinguish a missing wheel from an engine this machine cannot run."""
    if sys.platform == "darwin" and platform.machine() == "arm64":
        if int(platform.mac_ver()[0].split(".")[0] or 0) < 27:
            return "Uzu requires macOS 27 or later on Apple Silicon."
    elif sys.platform == "linux":
        try:
            from roomkit_providers import _native

            if "uzu-vulkan" not in _native._engines:
                raise ImportError
        except (ImportError, AttributeError, OSError):
            return "Uzu requires a Vulkan-enabled build of roomkit-providers and Vulkan 1.3."
    else:
        return "Uzu requires Apple Silicon with macOS 27+ or Linux with Vulkan 1.3."
    if _module_present("roomkit_providers.llm.uzu"):
        try:
            from roomkit_providers.llm.uzu import Uzu, UzuConfig

            if (
                not hasattr(Uzu, "prepare_model")
                or "download_missing" not in UzuConfig.model_fields
            ):
                return "Install roomkit-providers with Mirai model management. See the README."
        except (ImportError, AttributeError, OSError) as exc:
            return f"Unable to load Uzu: {exc}"
    return None


@cache
def missing_modules(key: str) -> tuple[str, ...]:
    """Modules the feature needs that this install does not have."""
    if key == "uzu" and uzu_unsupported():
        return ("Uzu engine",)
    probes = FEATURES[key].probes
    if key == "phonon" and native_phonon():
        probes = ("huggingface_hub",)
    absent = tuple(m for m in probes if not _module_present(m))
    if key == "mlx-audio":
        if not mlx_runtime.supported():
            return (*absent, "Apple silicon")
        if mlx_runtime.interpreter() is None:
            return (*absent, "MLX Audio runtime")
    return absent


def refresh() -> None:
    """Forget what was probed: a component installed while the app runs."""
    uzu_unsupported.cache_clear()
    _module_present.cache_clear()
    missing_modules.cache_clear()
    importlib.invalidate_caches()


def is_available(key: str) -> bool:
    """Whether every module the feature needs is importable."""
    return not missing_modules(key)


def install_command(key: str) -> str:
    """The command that completes the install for this feature."""
    return f"pip install '{DISTRIBUTION}[{FEATURES[key].extra}]'"


def native_unsupported(what: str) -> str | None:
    """Keep the component installer aligned with the wheel markers."""
    if sys.implementation.name == "cpython":
        if sys.platform == "darwin" and platform.machine() == "arm64":
            if int(platform.release().split(".")[0]) >= 25:
                return None
        elif sys.platform == "linux" and platform.machine() == "x86_64":
            return None
    return f"{what} CPython on macOS 26+ (Apple Silicon) or Linux x86-64."


def native_realtime_unsupported() -> str | None:
    return native_unsupported("Gemini Live 1, Duplex 1 and Fish Audio require")


def unavailable_reason(key: str) -> str | None:
    """A sentence explaining what is missing, or ``None`` if the feature works.

    Written to be shown as-is: in the chat, in a tooltip, next to a combo item.
    """
    if is_available(key):
        return None
    if key == "native-realtime" and (reason := native_realtime_unsupported()):
        return reason
    if key == "wakeword-tinyasr" and (reason := native_unsupported("TinyASR requires")):
        return reason
    if key == "mlx-audio" and (reason := mlx_runtime.unavailable(missing_modules(key))):
        return reason
    if key == "uzu" and (reason := uzu_unsupported()):
        return reason
    label = FEATURES[key].label
    refused = FEATURES[key].python_refused()
    if refused is not None:
        return f"{label} {refused}"
    if key == "mlx-audio":
        return "Install MLX Audio in Models & components → Components."
    if getattr(sys, "frozen", False):
        # A frozen build bundles its extras; a gap here is a packaging bug, and
        # telling the user to pip install into a .app would not help them.
        return f"{label} is not included in this build."
    # Not a pip command: it is wrong in a source checkout (uv sync) and a uv
    # tool install (no pip); the Components tab gives the one that fits, and
    # installs it where it can.  --doctor still prints the commands.
    return f"{label} is not installed — add it in Settings → Models & components → Components."


def require(key: str) -> None:
    """Raise :class:`FeatureUnavailableError` unless the feature is installed."""
    reason = unavailable_reason(key)
    if reason is not None:
        raise FeatureUnavailableError(reason, key)


def _version(distribution: str) -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version(distribution)
    except PackageNotFoundError:
        return "unknown"


def print_report(stream: TextIO | None = None) -> None:
    """Write the ``--doctor`` report to *stream*, stdout by default.

    A Windows pipe, or ``--doctor > file`` on Windows, is cp1252, which has no
    ✓ or ✗: print() would raise UnicodeEncodeError.  The marks fall back to
    ASCII where the stream cannot carry them, and any other character it
    cannot (an accented interpreter path) is replaced.
    """
    if stream is None:
        stream = sys.stdout
    if stream is None:  # a windowed build has no console
        return
    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        "✓✗".encode(encoding)
        marks = ("✓", "✗")
    except UnicodeEncodeError:
        marks = ("ok", "--")
    report = format_report(marks)
    print(report.encode(encoding, "replace").decode(encoding), file=stream)  # noqa: T201


def format_report(marks: tuple[str, str] = ("✓", "✗")) -> str:
    """Render the ``--doctor`` report: environment, then feature by feature.

    *marks* flag a feature as available and missing, in that order.
    """
    lines = [
        f"{DISTRIBUTION} {_version(DISTRIBUTION)}  (roomkit {_version('roomkit')})",
        f"Python {sys.version.split()[0]} on {sys.platform}"
        + ("  [frozen build]" if getattr(sys, "frozen", False) else ""),
        f"Interpreter: {sys.executable}",
        "",
    ]
    width = max(len(f.label) for f in FEATURES.values())
    missing: list[str] = []
    for key, feature in FEATURES.items():
        absent = missing_modules(key)
        mark = marks[1] if absent else marks[0]
        line = f"  {mark} {feature.label.ljust(width)}"
        if absent:
            refused = uzu_unsupported() if key == "uzu" else feature.python_refused()
            if refused:
                line += f"  {refused}"
            else:
                line += f"  missing: {', '.join(absent)}"
            missing.append(key)
        lines.append(line)

    lines.append("")
    if not missing:
        lines.append("All features available.")
        return "\n".join(lines)
    if getattr(sys, "frozen", False):
        lines.append(f"{len(missing)} feature(s) missing from this build.")
        return "\n".join(lines)

    # Two features can share one extra (a vendor SDK and its realtime
    # transport), so dedupe while keeping registry order.
    # No command installs a feature this Python refuses: its line says why.
    if "mlx-audio" in missing:
        missing.remove("mlx-audio")
        reason = mlx_runtime.unavailable(missing_modules("mlx-audio"))
        lines.append(reason or "Install MLX Audio in Models & components → Components.")
    wanted = list(
        dict.fromkeys(
            FEATURES[k].extra
            for k in missing
            if FEATURES[k].python_refused() is None and not (k == "uzu" and uzu_unsupported())
        )
    )
    combinable = [e for e in wanted if e not in EXCLUSIVE_EXTRAS]
    if combinable:
        lines.append(
            f"To install everything missing:\n"
            f"  pip install '{DISTRIBUTION}[{','.join(combinable)}]'"
        )
    exclusive = [e for e in wanted if e in EXCLUSIVE_EXTRAS]
    if exclusive:
        if combinable:
            lines.append("")
        lines.append("These pin conflicting transformers versions — install at most one:")
        lines.extend(f"  pip install '{DISTRIBUTION}[{extra}]'" for extra in exclusive)
    return "\n".join(lines)
