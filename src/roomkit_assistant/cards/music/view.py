"""Now playing in the assistant carousel. Playback outlives a conversation."""

from __future__ import annotations

from time import monotonic

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QImageReader,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QPushButton, QWidget

from roomkit_assistant.cards.base import CardButton
from roomkit_assistant.cards.music.model import MusicCard
from roomkit_assistant.icons import svg_icon


def _time(seconds: float) -> str:
    minutes, remainder = divmod(int(seconds), 60)
    return f"{minutes}:{remainder:02d}"


def _cover(data: bytes) -> QImage:
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.ReadOnly)
    reader = QImageReader(buffer)
    if reader.format().data() not in (b"jpeg", b"png", b"webp"):
        return QImage()
    size = reader.size()
    if size.isEmpty() or size.width() * size.height() > 16_000_000:
        return QImage()
    reader.setScaledSize(size.scaled(512, 512, Qt.KeepAspectRatio))
    return reader.read()


class MusicButton(CardButton):
    """One slot, including when a player changes tracks or Live ends."""

    dismissed = Signal()
    visibility = Signal(bool)
    command = Signal(str)
    color = "#a9d8ff"

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.current = False
        self.track = MusicCard()
        self._received = monotonic()
        self._controls = False
        self._player = ""
        self._message = ""
        self._busy = False
        self._cover = QImage()
        self.action = self._key("x-mark", "Hide music card")
        self.action.clicked.connect(self.dismissed)
        self.previous = self._key("track-previous", "Previous track")
        self.play_pause = self._key("play-pause", "")
        self.next = self._key("track-next", "Next track")
        self.previous.clicked.connect(lambda: self.command.emit("previous"))
        self.play_pause.clicked.connect(lambda: self.command.emit("play_pause"))
        self.next.clicked.connect(lambda: self.command.emit("next"))
        self.present(False)

    def _key(self, name: str, label: str) -> QPushButton:
        button = QPushButton(self)
        button.setAccessibleName(label)
        button.setToolTip(label)
        button.setIcon(svg_icon(name, size=44))
        button.setCursor(Qt.PointingHandCursor)
        return button

    def set_cover(self, data: bytes = b"") -> None:
        self._cover = _cover(data) if data else QImage()
        self.update()

    def display(
        self, track: MusicCard, player: str, message: str, controls: bool, busy: bool
    ) -> None:
        if self.track is not track:
            self._received = monotonic()
        self.track = track
        self._player = player
        self._message = message
        self._controls = controls
        self._busy = busy
        self.present(self.current)

    def showEvent(self, event) -> None:  # noqa: N802
        self.visibility.emit(True)

    def hideEvent(self, event) -> None:  # noqa: N802
        self.visibility.emit(False)

    def present(self, current: bool) -> None:
        super().present(current)
        self.setCursor(Qt.ArrowCursor if current else Qt.PointingHandCursor)
        self.action.setVisible(current)
        for button in (self.previous, self.play_pause, self.next):
            button.setVisible(current and self._controls)
            button.setEnabled(not self._busy)
        track = self.track
        icon, title = {
            True: ("pause-solid", "Pause"),
            False: ("play-solid", "Play"),
            None: ("play-pause", "Play or pause"),
        }[track.playing]
        if self.play_pause.accessibleName() != title:
            self.play_pause.setIcon(svg_icon(icon, "#20294b", 44))
            self.play_pause.setAccessibleName(title)
        for button in (self.previous, self.play_pause, self.next):
            button.setToolTip(f"{button.accessibleName()} · {self._player or 'System media keys'}")
        self.setAccessibleName(
            ". ".join(
                filter(
                    None, [self._status(), track.title, track.artist, track.album, track.source]
                )
            )
        )
        self.update()

    def _status(self) -> str:
        if self._message:
            return self._message
        return {True: "Now playing", False: "Paused", None: "Music"}[self.track.playing]

    def position(self) -> float | None:
        track = self.track
        if track.position is None:
            return None
        elapsed = monotonic() - self._received if track.playing else 0
        return min(track.position + elapsed, track.duration or 86400)

    def resizeEvent(self, event) -> None:  # noqa: N802
        w, h = self.width(), self.height()
        diameter = max(28, round(min(w * 0.106, h * 0.236)))
        for button, x in (
            (self.previous, 0.32),
            (self.play_pause, 0.5),
            (self.next, 0.68),
            (self.action, 0.935),
        ):
            primary = button is self.play_pause
            close = button is self.action
            size = max(24, round(diameter * 0.68)) if close else diameter
            button.setGeometry(
                round(x * w - size / 2),
                round(h * (0.15 if close else 0.825) - size / 2),
                size,
                size,
            )
            icon = round(size * (0.63 if close else 0.5))
            button.setIconSize(QSize(icon, icon))
            fill = "#f0f5ff" if primary else "transparent"
            hover = "white" if primary else "#25ffffff"
            button.setStyleSheet(
                f"QPushButton {{ border: 1px solid transparent; border-radius: {size // 2}px;"
                f"background: {fill}; padding: 0; }}"
                f"QPushButton:hover {{ background: {hover}; }}"
                "QPushButton:focus { border-color: #86deff; }"
            )

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        track = self.track
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        gradient = QLinearGradient(box.topLeft(), box.bottomRight())
        gradient.setColorAt(0, QColor("#fa3e527b"))
        gradient.setColorAt(1, QColor("#f5131937"))
        p.setBrush(gradient)
        border = "#99ffffff" if self.current or self.underMouse() else "#44ffffff"
        p.setPen(QPen(Qt.white, 2) if self.hasFocus() else QPen(QColor(border), 1))
        radius = min(w * 0.07, h * 0.14)
        p.drawRoundedRect(box, radius, radius)
        pad = w * 0.052
        unit = max(10, min(h * 0.072, w * 0.036))

        def line(
            text: str,
            x: float,
            y: float,
            right: float,
            size: float,
            ink: str,
            *,
            bold: bool = False,
            align=Qt.AlignLeft,
        ) -> None:
            font = QFont()
            font.setPixelSize(round(size))
            if bold:
                font.setWeight(QFont.DemiBold)
            p.setFont(font)
            p.setPen(QColor(ink))
            value = p.fontMetrics().elidedText(text, Qt.ElideRight, round(right - x))
            p.drawText(
                QRectF(x, y * h - size, right - x, size * 2),
                align | Qt.AlignVCenter | Qt.TextSingleLine,
                value,
            )

        controls = self.current and self._controls
        right = w - pad
        label_end = 0.866 * w if self.current else right
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.color))
        for i, length in enumerate((0.42, 0.92, 0.64, 0.35)):
            p.drawRoundedRect(
                QRectF(
                    pad + unit * i * 0.28, 0.15 * h - length * unit / 2, 0.16 * unit, length * unit
                ),
                1,
                1,
            )
        line(self._status(), pad + 1.6 * unit, 0.15, w * 0.58, unit, self.color, bold=True)
        line(track.source, 0.59 * w, 0.15, label_end, unit, "#d5ddf3", align=Qt.AlignRight)

        center = h * (0.465 if controls else 0.588)
        side = min(w * 0.255, h * (0.39 if controls else 0.56))
        art = QRectF(pad, center - side / 2, side, side)
        self._draw_cover(p, art)
        left = art.right() + pad * 0.8
        details = "  ·  ".join(filter(None, (track.artist, track.album)))
        progress = bool(track.duration and track.position is not None)
        title_y = center / h - (
            0.113 if details and progress else 0.065 if details or progress else 0
        )
        line(
            track.title or "Music controls",
            left,
            title_y,
            right,
            unit * 1.55,
            "#ffffff",
            bold=True,
        )
        if details:
            line(details, left, title_y + 0.139, right, unit * 1.06, "#d9e2fa")
        if progress and track.duration:
            pos = self.position() or 0
            y = center + side * 0.36
            size = max(10, unit * 0.85)
            line(_time(pos), left, y / h, left + size * 4, size, "#c9d5ef")
            line(
                _time(track.duration),
                right - size * 4,
                y / h,
                right,
                size,
                "#c9d5ef",
                align=Qt.AlignRight,
            )
            start, end = left + size * 3.3, right - size * 3.3
            if start < end:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#49d1def8"))
                p.drawRoundedRect(QRectF(start, y - 2, end - start, 4), 2, 2)
                p.setBrush(QColor(self.color))
                width = (end - start) * pos / track.duration
                p.drawRoundedRect(QRectF(start, y - 2, width, 4), 2, 2)
                p.drawEllipse(QPointF(start + width, y), 3, 3)
        p.end()

    def _draw_cover(self, p: QPainter, area: QRectF) -> None:
        p.save()
        side = area.width()
        path = QPainterPath()
        path.addRoundedRect(area, side * 0.15, side * 0.15)
        p.setClipPath(path)
        if not self._cover.isNull():
            p.drawImage(area, self._cover)
        else:
            # A record sleeve for services that don't expose artwork.
            fill = QLinearGradient(area.topLeft(), area.bottomRight())
            fill.setColorAt(0, QColor("#aac7ef"))
            fill.setColorAt(1, QColor("#867abb"))
            p.fillRect(area, fill)
            center = area.center()
            disc = QRadialGradient(center, side * 0.46)
            for fraction, color in (
                (0, "#14172e"),
                (0.33, "#252347"),
                (0.7, "#3c4269"),
                (1, "#171a37"),
            ):
                disc.setColorAt(fraction, QColor(color))
            p.setPen(Qt.NoPen)
            p.setBrush(disc)
            p.drawEllipse(center, side * 0.44, side * 0.44)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor("#427f96bc"), 0.65))
            for factor in (0.24, 0.29, 0.34, 0.39):
                p.drawEllipse(center, side * factor, side * factor)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#c6dbff"))
            p.drawEllipse(center, side * 0.15, side * 0.15)
            p.setBrush(QColor("#262a51"))
            p.drawEllipse(center, side * 0.036, side * 0.036)
        p.restore()
