"""An isolated MLX Audio interpreter on Apple silicon, separate from Assistant's Python."""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

from roomkit_assistant.paths import data_dir

VERSION = "0.6.12"
OVERRIDE = "ROOMKIT_MLX_AUDIO_PYTHON"
STT_ADAPTER = "roomkit.voice.stt.streaming"
MLX_PROVIDER = "roomkit_providers.stt.mlx_audio"
BRIDGE = (STT_ADAPTER, MLX_PROVIDER)


def supported() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def directory() -> Path:
    return data_dir() / "runtimes" / f"mlx-audio-{VERSION}"


def interpreter() -> Path | None:
    """Keep the venv symlink. Resolving it starts the base Python without MLX."""
    if value := os.environ.get(OVERRIDE, "").strip():
        path = Path(value).expanduser()
    else:
        root = directory()
        if not (root / ".ready").is_file():
            return None
        path = root / "bin" / "python"
    if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
        return path
    return None


def unavailable(absent: tuple[str, ...]) -> str | None:
    if not supported():
        return "MLX Audio needs a Mac running on Apple silicon."
    if STT_ADAPTER in absent:
        return "MLX Audio needs RoomKit 0.124.0 or later with StreamingSTTAdapter."
    if MLX_PROVIDER in absent:
        return (
            "Install a build of roomkit-providers with MLX Audio support. "
            "See the MLX Audio setup in the README."
        )
    if os.environ.get(OVERRIDE, "").strip() and interpreter() is None:
        return f"Provide an absolute path to an executable Python in {OVERRIDE} or unset it."
    return None


def install_command(uv: str) -> tuple[str, ...]:
    """Run the standalone installer under uv, including from the bundled app."""
    return (
        uv,
        "run",
        "--no-config",
        "--no-project",
        "--python",
        "3.12",
        "--isolated",
        str(Path(__file__).with_name("install_mlx_audio.py")),
        uv,
        str(directory()),
        VERSION,
    )
