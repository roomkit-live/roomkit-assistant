"""Placement, selection and gestures only. Card owners supply the widgets."""

from __future__ import annotations

from time import monotonic

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import QAbstractButton, QApplication, QPushButton, QWidget

from roomkit_assistant.cards.base import CardButton


class CardCarousel(QWidget):
    changed = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.cards: dict[str, CardButton] = {}
        self.selected = ""
        self._press: QPointF | None = None
        self._dragged = False
        self._wheel = 0
        self._last_wheel = 0.0
        self._offset = 0.0
        self._slide = QVariantAnimation(self)
        self._slide.setDuration(230)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self._slide.valueChanged.connect(self._position)
        self.previous = self._arrow("‹", "Previous card", -1)
        self.next = self._arrow("›", "Next card", 1)
        for key, button in ((Qt.Key_Left, self.previous), (Qt.Key_Right, self.next)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(button.click)
        self.hide()

    def _arrow(self, symbol: str, label: str, step: int) -> QPushButton:
        button = QPushButton(symbol, self)
        button.setAccessibleName(label)
        button.setCursor(Qt.PointingHandCursor)
        button.setStyleSheet(
            "QPushButton { color: white; background: transparent; border: 1px solid transparent;"
            "border-radius: 16px; font-size: 32px; padding: 0; }"
            "QPushButton:hover { background: #40152548; }"
            "QPushButton:focus { border-color: white; }"
        )
        button.clicked.connect(lambda: self.move_by(step))
        return button

    def add(self, key: str, button: CardButton, *, select: bool = False) -> None:
        button.installEventFilter(self)
        for child in button.findChildren(QAbstractButton):
            child.installEventFilter(self)
        button.clicked.connect(lambda: self._clicked(key))
        self.attach(key, button, select=select)

    def attach(self, key: str, button: CardButton, *, select: bool = True) -> None:
        """Insert a wired button, including a previously dismissed card."""
        if key in self.cards:
            raise ValueError(f"Duplicate card id {key!r}")
        self.cards[key] = button
        if not self.selected or (select and not self.cards[self.selected].priority):
            self.selected = key
        self._arrange()

    def reveal(self, key: str, *, center: bool = False) -> None:
        """Bring an off-screen reply into view without displacing an approval."""
        if (
            key != self.selected
            and (center or self.cards[key].isHidden())
            and not self.cards[self.selected].priority
            and self._press is None
        ):
            self.selected = key
            self._arrange()

    def display_state(self, key: str) -> str:
        """Describe the actual view, including when the clock hides all cards."""
        if key not in self.cards:
            return "dismissed"
        if not self.isVisible():
            return "hidden"
        card = self.cards[key]
        if not card.isVisible():
            return "offscreen"
        return "center" if card.current else "side"

    def remove(self, key: str, *, keep: bool = False) -> None:
        button = self.cards.pop(key)
        button.hide()
        if not keep:
            button.deleteLater()
        if self.selected == key:
            self.selected = next(
                (k for k, b in self.cards.items() if b.priority), next(iter(self.cards), "")
            )
        self._arrange()

    def _arrange(self) -> None:
        self._slide.stop()
        if self._press is not None:
            self._dragged = True
        for key, button in self.cards.items():
            button.present(key == self.selected)
        self._position(0)
        self.changed.emit()

    def _clicked(self, key: str) -> None:
        button = self.cards[key]
        if key == self.selected:
            button.activated.emit()
        else:
            self.move_by(-1 if button.geometry().center().x() < self.width() / 2 else 1)

    def move_by(self, step: int) -> None:
        if len(self.cards) < 2 or not self.isVisible():
            return
        keys = list(self.cards)
        old = self.cards[self.selected]
        focused = QApplication.focusWidget()
        focus = old.hasFocus() or (focused is not None and old.isAncestorOf(focused))
        origin = keys.index(self.selected)
        index = (origin + step) % len(keys)
        if len(keys) == 2:
            step = index - origin
        self.selected = keys[index]
        current = self.cards[self.selected]
        old.present(False)
        current.present(True)
        if focus:
            current.setFocus()
        self._animate(self._offset + step)

    def _animate(self, start: float) -> None:
        self._slide.stop()
        self._slide.setStartValue(float(start))
        self._slide.setEndValue(0.0)
        self._slide.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._slide.stop()
        self._press = None
        self._position(0)

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._position(0)

    def _position(self, offset: float) -> None:
        self._offset = offset
        count = len(self.cards)
        w, h = self.width(), self.height()
        nav = min(68, max(40, round(h * 0.21)))
        for button, sign in ((self.previous, -1), (self.next, 1)):
            button.setVisible(count > 1)
            button.setGeometry(round(w / 2 + sign * nav * 1.5 - nav / 2), h - nav, nav, nav)
        if not count:
            return
        height = h - nav
        wide = w >= 800
        width = min(w * (0.38 if wide else 0.81), max(340, height * 2.45))
        gap = width * 0.05
        side = 0.75 if wide else 0.89
        stride = width * (1 + side) / 2 + gap
        index = list(self.cards).index(self.selected)
        center = w / 2
        if count == 2 and wide:
            center += (index - offset - 0.5) * (width * side + gap)
        for i, item in enumerate(self.cards.values()):
            slot = i - index + offset
            if count > 2:
                slot = (slot + count / 2) % count - count / 2
            scale = 1 - (1 - side) * min(abs(slot), 1)
            x = center + slot * stride
            visible = abs(slot) < 1.5 and x + width * scale / 2 > 0 and x - width * scale / 2 < w
            if visible:
                item.setGeometry(
                    round(x - width * scale / 2),
                    round(height * (1 - scale) / 2),
                    round(width * scale),
                    round(height * scale),
                )
            item.setVisible(visible)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if len(self.cards) < 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        center = self.next.geometry().center().y()
        if len(self.cards) > 7:
            p.setPen(Qt.white)
            index = list(self.cards).index(self.selected) + 1
            p.drawText(
                0, center - 15, self.width(), 30, Qt.AlignCenter, f"{index} / {len(self.cards)}"
            )
        else:
            d = self.next.height() * 0.16
            x = self.width() / 2 - (len(self.cards) + 0.5) * d
            p.setPen(Qt.NoPen)
            for button in self.cards.values():
                width = d * (3 if button.current else 1)
                color = button.color
                p.setBrush(QColor("white" if button.current else color))
                p.drawRoundedRect(QRectF(x, center - d / 2, width, d), d / 2, d / 2)
                x += width + d
        p.end()

    def wheelEvent(self, event) -> None:  # noqa: N802
        if len(self.cards) < 2:
            return
        now = monotonic()
        if now - self._last_wheel > 0.2 or event.phase() == Qt.ScrollBegin:
            self._wheel = 0
        self._last_wheel = now
        pixels = event.pixelDelta()
        delta = pixels if not pixels.isNull() else event.angleDelta()
        if abs(self._wheel) < 45 and event.phase() != Qt.ScrollMomentum:
            self._wheel += delta.x() or delta.y()
            if abs(self._wheel) >= 45:
                self.move_by(-1 if self._wheel > 0 else 1)
        event.accept()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        # Qt also delivers a single-finger touchscreen gesture as mouse events.
        # A swipe starting on an action must never trigger that action.
        kind = event.type()
        if kind == QEvent.Wheel:
            self.wheelEvent(event)
            return True
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._press = event.globalPosition()
            self._dragged = False
        elif self._press is not None and kind in (QEvent.MouseMove, QEvent.MouseButtonRelease):
            delta = event.globalPosition() - self._press
            if delta.manhattanLength() > QApplication.startDragDistance():
                self._dragged = True
            if kind == QEvent.MouseButtonRelease:
                self._press = None
            if self._dragged:
                watched.setDown(False)
                dx = delta.x() if abs(delta.x()) > abs(delta.y()) else 0
                if len(self.cards) > 1:
                    self._slide.stop()
                    self._position(max(-0.85, min(0.85, dx / self.cards[self.selected].width())))
                    if kind == QEvent.MouseButtonRelease:
                        if abs(dx) >= min(65, self.width() * 0.08):
                            self.move_by(-1 if dx > 0 else 1)
                        else:
                            self._animate(self._offset)
                return True
        return False
