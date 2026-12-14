"""Preview generated images. Tapping the central picture opens the chat's viewer."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage

from roomkit_assistant.cards.gallery.model import Gallery
from roomkit_assistant.cards.painting import Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.widgets.image_attachments import show_image


class GalleryButton(Panel):
    header_icon = "photo"
    private = True
    data: Gallery

    def heading(self) -> str:
        return "Generated image"

    def pages(self) -> int:
        return len(self.data.images)

    def summary(self) -> str:
        return self.data.images[self.page].name

    def display(self, data: Gallery) -> None:
        self._image = QImage()
        super().display(data)

    def turn(self, delta: int) -> None:
        self._image = QImage()
        super().turn(delta)

    def present(self, current: bool) -> None:
        super().present(current)
        self.setCursor(Qt.PointingHandCursor)

    def activate(self) -> None:
        self.interacted.emit()
        show_image(self.data.images[self.page], self.window())

    def draw(self, c: Canvas) -> None:
        if self._image.isNull():
            self._image = self.data.images[self.page].image()
        if self._image.isNull():
            return
        ratio = min(0.88 * c.w / self._image.width(), 0.69 * c.h / self._image.height())
        box = QRectF(0, 0, self._image.width() * ratio, self._image.height() * ratio)
        box.moveCenter(QRectF(0, c.h * 0.25, c.w, c.h * 0.7).center())
        c.p.drawImage(box, self._image)
