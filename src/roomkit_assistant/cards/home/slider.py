"""A dimmer or white-temperature track. Preview while dragging and commit once."""

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QSlider, QWidget


class LightSlider(QSlider):
    committed = Signal(int)

    def __init__(self, parent: QWidget, *, white: bool = False) -> None:
        super().__init__(Qt.Horizontal, parent)
        self.white = white
        self.reported: int | None = None
        self.setRange(2000 if white else 0, 6500 if white else 100)
        self.setSingleStep(100 if white else 1)
        self.setPageStep(500 if white else 10)
        self.setAccessibleName("White temperature in kelvin" if white else "Brightness in percent")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self._key_moved = False

    def display(self, value: int | None) -> None:
        self.reported = value
        self._key_moved = False
        self.setSliderDown(False)
        self.setValue(value if value is not None else self.minimum())
        self.update()

    def _ends(self) -> tuple[float, float]:
        return 12.0, max(13.0, self.width() - (67 if self.white else 56))

    def _move_to(self, x: float) -> None:
        left, right = self._ends()
        step = self.singleStep()
        part = max(0.0, min(1.0, (x - left) / (right - left)))
        self.setValue(
            self.minimum() + round(part * (self.maximum() - self.minimum()) / step) * step
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and event.position().x() <= self._ends()[1] + 10:
            self.setSliderDown(True)
            self._move_to(event.position().x())
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self.isSliderDown():
            self._move_to(event.position().x())
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.isSliderDown():
            self._move_to(event.position().x())
            self.setSliderDown(False)
            event.accept()
            self.committed.emit(self.value())

    def event(self, event) -> bool:
        if event.type() == QEvent.ShortcutOverride and event.key() in (Qt.Key_Left, Qt.Key_Right):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        before = self.value()
        super().keyPressEvent(event)
        self._key_moved |= self.value() != before
        self.update()

    def keyReleaseEvent(self, event) -> None:  # noqa: N802
        if self._key_moved and not event.isAutoRepeat():
            self._key_moved = False
            self.committed.emit(self.value())
        super().keyReleaseEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        # Wheel gestures belong to the carousel.
        event.ignore()

    def hideEvent(self, event) -> None:  # noqa: N802
        self.display(self.reported)
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        left, right = self._ends()
        y = self.height() / 2
        known = self.reported is not None or self.isSliderDown() or self._key_moved
        x = left + (right - left) * (self.value() - self.minimum()) / (
            self.maximum() - self.minimum()
        )
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setOpacity(1 if self.isEnabled() else 0.6)
            painter.setPen(Qt.NoPen)
            track = QRectF(left, y - 4, right - left, 8)
            if self.white:
                gradient = QLinearGradient(left, 0, right, 0)
                gradient.setColorAt(0, QColor("#ffab58"))
                gradient.setColorAt(0.52, QColor("#fff2ce"))
                gradient.setColorAt(1, QColor("#a4d1ff"))
                painter.setBrush(gradient)
            else:
                painter.setBrush(QColor("#53677a"))
            painter.drawRoundedRect(track, 4, 4)
            if known:
                if not self.white:
                    painter.setBrush(QColor("#83e3cf"))
                    painter.drawRoundedRect(QRectF(left, y - 4, x - left, 8), 4, 4)
                painter.setBrush(QColor("#ffffff"))
                painter.setPen(QPen(QColor("#184551"), 2))
                painter.drawEllipse(QPointF(x, y), 10, 10)
            if self.hasFocus():
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(QColor("#a4e5ff"), 1))
                painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 9, 9)
            painter.setPen(Qt.white)
            font = painter.font()
            font.setPixelSize(max(11, min(15, round(self.height() * 0.32))))
            font.setWeight(font.Weight.DemiBold)
            painter.setFont(font)
            value = f"{self.value()} K" if self.white else f"{self.value()}%"
            painter.drawText(
                self.rect().adjusted(0, 0, -2, 0),
                Qt.AlignRight | Qt.AlignVCenter,
                value if known else "—",
            )
