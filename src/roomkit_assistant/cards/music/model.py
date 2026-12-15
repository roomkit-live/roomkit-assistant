"""Data the model can present on the full-screen home. Actions belong to the app."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar

from roomkit_assistant.cards.schema import CorrectableCardError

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


class MusicMetadataError(CorrectableCardError):
    instruction = (
        "Retry only show_card once now with type music and action show. Send only confirmed "
        "title, artist and source in data, or omit data for the local player. "
        "Do not repeat playback or the lookup."
    )


@dataclass(frozen=True)
class MusicCard:
    id: ClassVar[str] = "now_playing"
    usage: ClassVar[str] = (
        "title, artist, album, source, artwork (HTTPS), duration and position in seconds, "
        "playing (boolean). All optional. Omit data for the local player."
    )
    title: str = ""
    artist: str = ""
    album: str = ""
    source: str = ""
    artwork: str = ""
    duration: float | None = None
    position: float | None = None
    playing: bool | None = None

    def result(self) -> dict[str, str | bool]:
        return {
            "id": self.id,
            "display": "Assistant mode",
            "playback_changed": False,
            "instruction": (
                "Display only. This call neither changes nor verifies playback. "
                "If playback was requested and no player command ran, use the music service. "
                "If no device is active, check available devices before trying again."
            ),
        }


def parse_card(arguments: dict[str, Any]) -> MusicCard:
    """One stable slot per player card. Never accept model-supplied handlers or markup."""
    if (
        arguments.get("type") != "music"
        or arguments.get("id", MusicCard.id) != MusicCard.id
        or arguments.keys() - {"type", "id", "data"}
    ):
        raise ValueError("Expected the music card with id now_playing")
    data = arguments.get("data")
    if data is None:
        return MusicCard()
    if not isinstance(data, dict):
        raise MusicMetadataError("Expected a music metadata object")
    if data.keys() - FIELDS.keys():
        raise MusicMetadataError("Unexpected music metadata fields")
    clean: dict[str, Any] = {}
    for key, value in data.items():
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if key in ("position", "duration"):
            if type(value) not in (int, float) or not 0 <= value <= 86400:
                raise MusicMetadataError(f"Invalid {key} in seconds")
        elif key == "playing":
            if not isinstance(value, bool):
                raise MusicMetadataError("Expected a boolean playing state")
        else:
            if not isinstance(value, str) or len(value) > (2048 if key == "artwork" else 512):
                raise MusicMetadataError(f"Invalid {key}")
            value = " ".join(value.split())
        clean[key] = value
    return MusicCard(**clean)
