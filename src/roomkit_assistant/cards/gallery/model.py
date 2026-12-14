"""Only images from the local drawing pipeline enter the carousel."""

from dataclasses import dataclass
from typing import ClassVar

from roomkit_assistant.images import ImageAttachment


@dataclass(frozen=True)
class Gallery:
    id: ClassVar[str] = "gallery"
    images: tuple[ImageAttachment, ...]
