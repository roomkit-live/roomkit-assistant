"""A local photo cropped to the width of its card."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImageReader, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from roomkit_assistant.view_assets import image_path


class ViewPhoto(QWidget):
    def __init__(self, image: QPixmap, description: str) -> None:
        super().__init__()
        self.setObjectName("viewPhoto")
        self.setAccessibleName(description)
        self.setFixedHeight(166)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._image = image

    @classmethod
    def load(cls, url: str, description: str) -> ViewPhoto | None:
        path = image_path(url)
        if path is None:
            return None
        reader = QImageReader(str(path), b"jpg")
        reader.setAutoDetectImageFormat(False)
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isEmpty() or size.width() * size.height() > 24_000_000:
            return None
        if max(size.width(), size.height()) > 1000:
            reader.setScaledSize(size.scaled(1000, 1000, Qt.KeepAspectRatio))
        image = reader.read()
        if image.isNull():
            return None
        return cls(QPixmap.fromImage(image), description)

    def paintEvent(self, event) -> None:  # noqa: N802
        image = self._image
        rect = QRectF(self.rect())
        scale = max(rect.width() / image.width(), rect.height() / image.height())
        width, height = rect.width() / scale, rect.height() / scale
        crop = QRectF((image.width() - width) / 2, (image.height() - height) / 2, width, height)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 12, 12)
        with QPainter(self) as painter:
            painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            painter.setClipPath(clip)
            painter.drawPixmap(rect, image, crop)
