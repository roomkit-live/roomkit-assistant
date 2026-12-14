"""Data the model can present on the full-screen home. Actions belong to the app."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar

FIELDS = {
    "title": {"type": "string"},
    "artist": {"type": "string"},
    "album": {"type": "string"},
    "source": {"type": "string", "description": "Player or service name."},
    "artwork": {"type": "string", "description": "Album cover HTTPS URL from the player."},
    "duration": {"type": "number", "description": "Track length in seconds."},
    "position": {"type": "number", "description": "Elapsed seconds."},
    "playing": {"type": "boolean"},
}


@dataclass(frozen=True)
class MusicCard:
    id: ClassVar[str] = "now_playing"
    title: str = ""
    artist: str = ""
    album: str = ""
    source: str = ""
    artwork: str = ""
    duration: float | None = None
    position: float | None = None
    playing: bool | None = None

    def result(self) -> dict[str, str]:
        return {"id": self.id, "display": "Assistant mode"}


def parse_card(arguments: dict[str, Any]) -> MusicCard:
    """One stable slot per player card. Never accept model-supplied handlers or markup."""
    if (
        arguments.get("type") != "music"
        or arguments.get("id", MusicCard.id) != MusicCard.id
        or arguments.keys() - {"type", "id", "data"}
    ):
        raise ValueError("Expected the music card with id now_playing")
    data = arguments.get("data", {})
    if not isinstance(data, dict) or data.keys() - FIELDS.keys():
        raise ValueError("Expected music metadata")
    clean: dict[str, Any] = {}
    for key, value in data.items():
        if key in ("position", "duration"):
            if type(value) not in (int, float) or not 0 <= value <= 86400:
                raise ValueError(f"Invalid {key} in seconds")
        elif key == "playing":
            if not isinstance(value, bool):
                raise ValueError("Expected a boolean playing state")
        else:
            if not isinstance(value, str) or len(value) > (2048 if key == "artwork" else 512):
                raise ValueError(f"Invalid {key}")
            value = " ".join(value.split())
        clean[key] = value
    return MusicCard(**clean)
