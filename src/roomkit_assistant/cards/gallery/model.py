"""Private image previews backed by local attachments."""

from dataclasses import dataclass
from typing import ClassVar

from roomkit_assistant.images import ImageAttachment


@dataclass(frozen=True)
class Gallery:
    id: ClassVar[str] = "gallery"
    images: tuple[ImageAttachment, ...]
