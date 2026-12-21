"""Optional, host-selected JPEG catalogue for interactive views."""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def _catalog(directory: str) -> dict[str, tuple[Path, str]]:
    if not directory:
        return {}
    folder = Path(directory)
    try:
        with (folder / "catalog.json").open(encoding="utf-8") as stream:
            entries = json.loads(stream.read(32_768))
    except (OSError, ValueError):
        return {}
    if not isinstance(entries, dict):
        return {}
    images = {}
    for key, title in entries.items():
        if (
            re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", key)
            and isinstance(title, str)
            and 0 < len(title) <= 128
        ):
            path = folder / f"{key}.jpg"
            if not path.is_symlink() and path.is_file():
                images[key] = (path, title)
        if len(images) == 32:
            break
    return images


def _images() -> dict[str, tuple[Path, str]]:
    return _catalog(os.environ.get("ROOMKIT_ASSISTANT_UI_CATALOG", ""))


def image_path(url: str) -> Path | None:
    """Resolve an exact key. The model never supplies a path to the decoder."""
    prefix = "asset://roomkit/"
    if url.startswith(prefix) and (entry := _images().get(url[len(prefix) :])):
        path, _ = entry
        if not path.is_symlink():
            return path
    return None


def caption_asset(text: str) -> str | None:
    """Some agents return a whole catalogue caption as a Text component."""
    keys = [key for key, (_, title) in _images().items() if title == text.strip()]
    return f"asset://roomkit/{keys[0]}" if len(keys) == 1 else None


def image_catalogue() -> dict[str, str]:
    """Only the keys and captions the agent can use, never local paths."""
    return {key: title for key, (_, title) in _images().items()}


def image_guidance() -> str:
    available = image_catalogue()
    if not available:
        return "No image assets are available."
    return (
        "For a visual request or a destination with a matching photo, put a component "
        'like {"kind":"image","id":"cover","asset":"KEY","description":"ALT TEXT"} '
        "after the title. Replace KEY with an exact catalogue key and ALT TEXT with a "
        "short description. Never substitute another location. Local catalogue: "
        + json.dumps(available, ensure_ascii=False)
    )
