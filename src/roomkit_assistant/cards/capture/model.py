"""Only local desktop tool results can produce a capture card."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, ClassVar

from roomkit_assistant.cards.gallery.model import Gallery
from roomkit_assistant.images import ImageAttachment

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Capture(Gallery):
    id: ClassVar[str] = "capture"
    photo: bool
    camera: str | None = None

    @classmethod
    def from_result(
        cls, name: str, arguments: dict[str, Any], output: str | list[Any]
    ) -> Capture | None:
        if name not in ("camera_capture", "screen_capture") or not isinstance(output, list):
            return None

        from roomkit.providers.ai import AIImagePart

        photo = name == "camera_capture"
        images = []
        for part in output:
            if not isinstance(part, AIImagePart):
                continue
            image = ImageAttachment(name="Photo" if photo else "Screenshot", data_url=part.url)
            try:
                image.bytes()
            except ValueError:
                logger.warning("Skipped an invalid or oversized capture preview")
                continue
            images.append(image)
        if not images:
            return None
        return cls(tuple(images), photo, arguments.get("camera") if photo else None)
