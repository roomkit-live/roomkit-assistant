"""Capability-driven lighting controls for one expanded device."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from roomkit_assistant.cards.home.reading import HomeTarget
from roomkit_assistant.cards.home.slider import LightSlider

# Keep swatches distinguishable against the dark card at small sizes.
_PALETTE = (
    ("Red", 0, "#ff6864"),
    ("Orange", 30, "#ff9c48"),
    ("Yellow", 55, "#ffe468"),
    ("Green", 120, "#51d985"),
    ("Cyan", 180, "#4bdaed"),
    ("Blue", 240, "#627bff"),
    ("Purple", 280, "#c37bff"),
    ("Pink", 330, "#ff6dac"),
)


def segment(parent: QWidget, label: str) -> QPushButton:
    button = QPushButton(label, parent)
    button.setCursor(Qt.PointingHandCursor)
    button.setCheckable(True)
    button.setStyleSheet(
        "QPushButton { color: #eef7ff; background: #16ffffff; border: 1px solid #32ffffff;"
        "font-size: 12px; font-weight: 600; border-radius: 10px; padding: 0; }"
        "QPushButton:checked { background: #9aefdc; color: #163943; }"
        "QPushButton:hover, QPushButton:focus { border-color: white; }"
        "QPushButton:disabled { color: #7296aa; }"
    )
    button.hide()
    return button


class LightControls(QWidget):
    requested = Signal(str, int)
    interacted = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_NoMousePropagation)
        self.target: HomeTarget | None = None
        self.brightness = LightSlider(self)
        self.temperature = LightSlider(self, white=True)
        self.brightness.committed.connect(lambda v: self.requested.emit("set_level", v))
        self.temperature.committed.connect(lambda v: self.requested.emit("set_white", v))
        self.caption = QLabel("Brightness", self)
        self.caption.setStyleSheet("background: transparent; color: #dfedf7; font-size: 12px;")
        self.color_tab = segment(self, "Color")
        self.white_tab = segment(self, "White")
        self.color_tab.clicked.connect(lambda: self._select(False))
        self.white_tab.clicked.connect(lambda: self._select(True))
        self.white = False
        self.swatches = []
        for name, hue, _ in _PALETTE:
            button = QPushButton(self)
            button.setToolTip(name)
            button.setAccessibleName(name)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(
                lambda _=False, angle=hue: self.requested.emit("set_color", angle)
            )
            self.swatches.append(button)
        self.hide()

    def _select(self, white: bool) -> None:
        self.white = white
        self._arrange()
        self.interacted.emit()

    def bind(self, target: HomeTarget | None, *, busy: bool) -> None:
        previous = self.target
        self.target = target
        if target and target is not previous:
            # Keep the selected tab when a refresh lacks a current mode for this light.
            same_light = previous and (previous.label, previous.room) == (
                target.label,
                target.room,
            )
            if not (same_light and target.color and target.tunable_white and target.mode is None):
                self.white = target.tunable_white and (not target.color or target.mode == "white")
        if target and (busy or target is not previous):
            self.brightness.display(target.level)
            self.temperature.display(target.kelvin)
        self.setEnabled(not busy)
        self.setVisible(bool(target and target.adjustable))
        self._arrange()

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._arrange()

    def _arrange(self) -> None:
        t = self.target
        if not t:
            return
        w, h = self.width(), self.height()
        has_modes = t.color or t.tunable_white
        both = t.color and t.tunable_white
        row = h // 2 if t.dimmable and has_modes else h
        self.caption.setVisible(t.dimmable)
        self.brightness.setVisible(t.dimmable)
        if t.dimmable:
            self.caption.setGeometry(0, 0, 77, row)
            self.brightness.setGeometry(78, 0, w - 78, row)
        height = min(48, row)
        top = h - row + (row - height) // 2
        offset = 0
        for tab, selected in ((self.color_tab, not self.white), (self.white_tab, self.white)):
            tab.setVisible(both)
            if both:
                tab.setChecked(selected)
                tab.setGeometry(offset, top + 3, 49, height - 6)
                offset += 53
        self.temperature.setVisible(t.tunable_white and self.white)
        self.temperature.setGeometry(offset, top, w - offset, height)
        span = (w - offset) / len(self.swatches)
        size = max(12, min(32, round(span) - 3, height - 5))
        for i, (button, (_, angle, color)) in enumerate(zip(self.swatches, _PALETTE, strict=True)):
            button.setVisible(t.color and not self.white)
            if not t.color or self.white:
                continue
            delta = abs(t.hue - angle) if t.hue is not None else 180
            selected = t.mode != "white" and min(delta, 360 - delta) <= 5
            button.setGeometry(
                round(offset + span * (i + 0.5) - size / 2), top + (height - size) // 2, size, size
            )
            if button.property("swatch") == f"{selected}-{size}":
                continue
            button.setProperty("swatch", f"{selected}-{size}")
            border = "3px solid white" if selected else "1px solid #48ffffff"
            button.setStyleSheet(
                f"QPushButton {{ background: {color}; border: {border};"
                f"border-radius: {size // 2}px; padding: 0; }}"
                "QPushButton:hover,QPushButton:focus { border: 2px solid white; }"
                "QPushButton:pressed { border: 4px solid white; }"
            )
