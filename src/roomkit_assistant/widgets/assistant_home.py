"""The full-screen home. All controls use the same session as the conversation."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import (
    QDateTime,
    QEasingCurve,
    QLocale,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QAbstractButton, QWidget

from roomkit_assistant.cards.carousel import CardCarousel
from roomkit_assistant.icons import svg_icon
from roomkit_assistant.widgets.live_captions import LiveCaptions

_ASSETS = Path(__file__).resolve().parents[1] / "assets"


def _font(size: float, weight: QFont.Weight = QFont.Medium) -> QFont:
    font = QFont()
    font.setPixelSize(round(size))
    font.setWeight(weight)
    return font


def _orb(p: QPainter, rect: QRectF, level: float) -> None:
    """Add a soft reflection and the audio wave to the standard button."""
    p.save()
    p.translate(rect.center())
    p.scale(rect.width(), rect.width())
    p.setPen(Qt.NoPen)
    reflection = QLinearGradient(-0.15, -0.48, 0.15, 0.48)
    reflection.setColorAt(0, QColor("#40ffffff"))
    reflection.setColorAt(0.6, QColor("#08ffffff"))
    reflection.setColorAt(1, QColor("#16ffffff"))
    p.setBrush(reflection)
    p.drawEllipse(QPointF(), 0.5, 0.5)
    p.setPen(QPen(Qt.white, 0.045, Qt.SolidLine, Qt.RoundCap))
    for index, amplitude in enumerate((0.05, 0.135, 0.21, 0.11, 0.05)):
        x = (index - 2) * 0.117
        y = amplitude + level * (0.10 if index % 2 else 0.055)
        p.drawLine(QPointF(x, -y), QPointF(x, y))
    p.restore()


class _Control(QAbstractButton):
    """A native button with a circular key, a labelled pill or the Live orb."""

    def __init__(self, parent: QWidget, symbol: str, name: str, *, caption: bool = False) -> None:
        super().__init__(parent)
        self.caption = caption
        self.symbol = ""
        self.diameter = 0.0
        self.level = 0.0
        self.unread = 0
        self.indicator = ""
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover)
        self.describe(symbol, name)

    def describe(self, symbol: str, name: str) -> None:
        if self.symbol == symbol and self.text() == name:
            return
        if self.symbol != symbol:
            self.symbol = symbol
            if symbol != "orb":
                self.setIcon(svg_icon(symbol, "#ffffff", 64))
        if self.text() != name:
            self.setText(name)
            self.setAccessibleName(name)
            self.setToolTip(name)
        self.update()

    def place(self, x: float, y: float, width: float, diameter: float, label: float = 0) -> None:
        self.diameter = diameter
        pad = 2 if self.caption else 0
        self.setGeometry(
            round(x - width / 2),
            round(y - diameter - pad),
            round(width),
            round(diameter + pad + label),
        )

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled() and not self.indicator:
            p.setOpacity(0.6)
        d = self.diameter
        pad = 2 if self.caption else 0
        w = d if self.caption else self.width()
        rect = QRectF((self.width() - w) / 2, pad, w, d).adjusted(1, 1, -1, -1)
        hovered = self.underMouse() and self.isEnabled()
        if self.isDown():
            rect.adjust(2, 2, -2, -2)
        elif hovered and self.caption:
            rect.translate(0, -2)
        p.setPen(QPen(QColor("#55e6eaff"), 1))
        fill = QLinearGradient(rect.topLeft(), rect.bottomRight())
        fill.setColorAt(0, QColor("#dc525e9c" if hovered else "#bc34437c"))
        fill.setColorAt(1, QColor("#e3354072" if hovered else "#ca182553"))
        p.setBrush(fill)
        p.drawRoundedRect(rect, d / 2, d / 2)
        if self.symbol == "orb":
            _orb(p, rect, self.level)
        else:
            middle = rect.center()
            if w > d + 3:
                middle.setX(rect.left() + d * 0.53)
                area = rect.adjusted(d * 0.99, 0, -d * 0.28, 0)
                self._label(p, area, d * 0.34)
            side = d * 0.45
            self.icon().paint(
                p, QRectF(middle.x() - side / 2, middle.y() - side / 2, side, side).toRect()
            )
            if self.unread:
                badge = QRectF(0, 0, d * 0.41, d * 0.33)
                badge.moveCenter(rect.topRight() + QPointF(-d * 0.14, d * 0.16))
                p.setBrush(QColor("#ffcf9d"))
                p.setPen(QPen(QColor("#302952"), 2))
                p.drawRoundedRect(badge, d * 0.16, d * 0.16)
                font = p.font()
                font.setBold(True)
                font.setPixelSize(round(d * 0.17))
                p.setFont(font)
                p.drawText(badge, Qt.AlignCenter, str(self.unread) if self.unread < 100 else "99+")
            elif self.indicator:
                p.setBrush(QColor(self.indicator or "#ffca91"))
                p.setPen(QPen(QColor("#302952"), 2))
                p.drawEllipse(rect.topRight() + QPointF(-0.11 * d, 0.12 * d), d * 0.088, d * 0.088)

        if self.caption:
            area = QRectF(0, pad + d, self.width(), self.height() - pad - d)
            self._label(p, area, area.height() * 0.54)
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(Qt.white, 2))
            p.drawRoundedRect(rect, d / 2, d / 2)
        p.end()

    def _label(self, p: QPainter, area: QRectF, size: float) -> None:
        p.setFont(_font(size))
        label = p.fontMetrics().elidedText(self.text(), Qt.ElideRight, int(area.width() - 2))
        p.setPen(Qt.white)
        p.drawText(area, Qt.AlignCenter, label)


class _Clock(QAbstractButton):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.compact = False
        self.reveal = QVariantAnimation(self)
        self.reveal.setStartValue(0.0)
        self.reveal.setEndValue(1.0)
        self.reveal.setDuration(440)
        self.reveal.setEasingCurve(QEasingCurve.OutCubic)
        self.reveal.valueChanged.connect(lambda _: self.update())
        self.setToolTip("Show or hide captions, tasks and shortcuts")
        self.refresh()

    def refresh(self) -> None:
        now = QDateTime.currentDateTime()
        date = QLocale.system().toString(now.date(), "dddd d MMMM")
        text = now.toString("HH:mm") + "\n" + date[:1].upper() + date[1:]
        if text != self.text():
            self.setText(text)
            self.setAccessibleName(text.replace("\n", ", ") + ". " + self.toolTip())

    def paintEvent(self, event) -> None:  # noqa: N802
        clock, date = self.text().split("\n")
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.reveal.state() == QVariantAnimation.Running:
            progress = self.reveal.currentValue()
            p.setOpacity(progress)
            p.translate(0, (1 - progress) * 0.06 * self.height())
        if self.compact:
            p.setFont(_font(min(self.width() * 0.3, self.height() * 0.64)))
            p.setPen(Qt.white)
            p.drawText(self.rect(), Qt.AlignCenter, clock)
            if self.hasFocus():
                p.drawLine(
                    self.width() // 2 - 14,
                    self.height() - 2,
                    self.width() // 2 + 14,
                    self.height() - 2,
                )
            p.end()
            return
        size = min(self.width() * 0.367, self.height() * 0.76)
        digits = _font(size, QFont.Light)
        digits.setLetterSpacing(QFont.AbsoluteSpacing, -size * 0.022)
        p.setFont(digits)
        p.setPen(Qt.white)
        center = self.width() / 2
        baseline = self.height() * 0.395
        p.setBrush(Qt.white)
        p.setPen(Qt.NoPen)
        for offset in (-0.15, 0.15):
            p.drawEllipse(QPointF(center, baseline + offset * size), 0.037 * size, 0.037 * size)
        p.setPen(Qt.white)
        for index, pair in enumerate(clock.split(":")):
            box = p.fontMetrics().tightBoundingRect(pair)
            x = center + (1 if index else -1) * size * 0.13
            x -= box.right() if index == 0 else box.left()
            p.drawText(QPointF(x, baseline - box.center().y()), pair)
        p.setFont(_font(max(17, size * 0.157), QFont.Normal))
        area = QRectF(0, self.height() * 0.745, self.width(), self.height() * 0.23)
        p.setPen(QColor("#55161a42"))
        p.drawText(area.translated(0, 1.5), Qt.AlignCenter, date)
        p.setPen(Qt.white)
        p.drawText(area, Qt.AlignCenter, date)
        if self.hasFocus():
            p.drawLine(
                QPointF(center - 25, self.height() - 2), QPointF(center + 25, self.height() - 2)
            )
        p.end()


class AssistantHome(QWidget):
    """Clock, current tasks and voice controls. Quiet mode hides task content."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self._lake = QPixmap()
        self._day = False
        self._quiet = False
        self.clock = _Clock(self)
        self.clock.clicked.connect(self._toggle_quiet)
        self.captions = LiveCaptions(self)
        self.captions.content_changed.connect(self._layout_clock)
        self.mic = _Control(self, "microphone", "Standby")
        self.mic.indicator = "#ffffff"
        self.light = _Control(self, "sun", "Day landscape")
        self.light.clicked.connect(self._toggle_light)
        self.exit = _Control(self, "collapse", "Exit full screen (Esc)")
        self.tasks = _Control(self, "layers", "")
        self.tasks.hide()
        self._task_counts = (0, 0)
        self.carousel = CardCarousel(self)
        self.carousel.changed.connect(self._show_cards)
        self.history = _Control(self, "history", "History", caption=True)
        self.options = _Control(self, "cog-6-tooth", "Settings", caption=True)
        self.voice = _Control(self, "orb", "Start Live", caption=True)
        self.chat = _Control(self, "chat-bubble", "Chat", caption=True)
        self.activity = _Control(self, "bell", "Activity", caption=True)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.clock.refresh)

    def showEvent(self, event) -> None:  # noqa: N802
        if self._lake.isNull():
            self._load_lake()
        self.clock.refresh()
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        self.clock.reveal.stop()
        self._lake = QPixmap()

    def reveal_cards(self) -> None:
        self._quiet = False

    def _toggle_quiet(self) -> None:
        self._quiet = not self._quiet
        self.show_controls(True)

    def show_controls(self, visible: bool) -> None:
        """Only the landscape and clock remain behind an open conversation panel."""
        self.setEnabled(visible)
        for control in (self.history, self.options, self.chat, self.activity, self.light):
            control.setVisible(visible and not self._quiet)
        for control in (self.voice, self.mic, self.exit):
            control.setVisible(visible)
        self._show_cards()
        self.update()

    def _toggle_light(self) -> None:
        self._day = not self._day
        if self._day:
            self.light.describe("moon", "Night landscape")
        else:
            self.light.describe("sun", "Day landscape")
        self._load_lake()

    def _load_lake(self) -> None:
        filename = "lake-day.jpg" if self._day else "lake-night.jpg"
        self._lake = QPixmap(str(_ASSETS / filename))
        self.update()

    def set_unread(self, count: int) -> None:
        self.activity.unread = count
        self.activity.setAccessibleName(f"Activity, {count} new" if count else "Activity")
        self.activity.setToolTip(self.activity.accessibleName())
        self.activity.update()

    def set_live(self, active: bool) -> None:
        if self.captions.active == active:
            return
        self.captions.set_live(active)
        self._layout_clock()

    def set_task_counts(self, running: int, approvals: int) -> None:
        self._task_counts = (running, approvals)
        self._show_cards()

    def _show_cards(self) -> None:
        count, approvals = self._task_counts
        title = f"{count} task{'s' if count != 1 else ''} running" if count else ""
        if approvals:
            title = f"{approvals} awaiting approval"
        self.tasks.describe("layers", title)
        self.tasks.setVisible(self.isEnabled() and self._quiet and bool(title))
        self.carousel.setVisible(
            self.isEnabled() and not self._quiet and bool(self.carousel.cards)
        )
        self._layout_clock()

    def _layout_clock(self) -> None:
        w, h = self.width(), self.height()
        live = self.isEnabled() and not self._quiet and self.captions.active
        cards = not self.carousel.isHidden()
        small = live and (cards or self.captions.in_turn)
        if cards != self.captions.compact:
            self.captions.compact = cards
            self.update()
        if small != self.clock.compact:
            self.clock.compact = small
            self.clock.reveal.stop()
            if not small and self.isVisible() and self.isEnabled() and not self._quiet:
                self.clock.reveal.start()
            self.update()
        self.captions.setVisible(live)
        if small:
            d = self.exit.height()
            x = min(w / 2, self.mic.x() - 1.4 * d)
            self.clock.setGeometry(round(x - d * 1.25), self.exit.y(), round(d * 2.5), d)
            top = self.exit.geometry().bottom() + round(h * 0.022)
            end = round(h * 0.39) if cards else round(h * 0.70)
            if cards:
                self.carousel.setGeometry(0, end, w, max(1, round(h * 0.709) - end))
            else:
                top += round(h * 0.115)
            span = round(min(w * 0.89, h * 1.32))
            self.captions.setGeometry((w - span) // 2, top, span, max(1, end - top))
            return
        if live:
            self.captions.setGeometry(0, round(h * 0.54), w, round(h * 0.12))
        width = min(w * 0.9, h * 0.71)
        height = min(w * 0.342, h * 0.35)
        center = h * 0.33
        if cards:
            narrow = w < h or w < 650
            height = min(w * 0.31, h * (0.18 if narrow else 0.235))
            width = min(w * 0.88, height * 2.1)
            center = self.exit.geometry().bottom() + height * 0.55 if narrow else h * 0.15
            top = round(center + height / 2 + h * 0.024)
            self.carousel.setGeometry(0, top, w, max(1, round(h * 0.709) - top))
        self.clock.setGeometry(
            round((w - width) / 2), round(center - height / 2), round(width), round(height)
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        w, h = self.width(), self.height()
        edge = w * 0.036
        d = max(40, min(76, w * 0.055, h * 0.069))
        gap = max(7, w * 0.01)
        end = w - edge
        top = h * 0.044 + d
        self.exit.place(end - d / 2, top, d, d)
        self.light.place(end - 1.5 * d - gap, top, d, d)
        self.mic.place(end - 2.5 * d - 2 * gap, top, d, d)
        self._layout_clock()
        self.tasks.place(w / 2, h * 0.525 + d, d * 5.3, d)
        base = min(h * 0.21, w * 0.16, max(w * 0.105, 102))
        label = max(30, min(76, w * 0.038, h * 0.055))
        dock = h * 0.95 - label
        for button, offset in (
            (self.history, -2.54),
            (self.options, -1.54),
            (self.chat, 1.54),
            (self.activity, 2.54),
        ):
            button.place(w / 2 + base * offset, dock, base, min(base * 0.72, h * 0.106), label)
        self.voice.place(w / 2, dock, base * 2.04, min(base * 1.22, h * 0.17), label)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.SmoothPixmapTransform | QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#101b46"))
        if not self._lake.isNull():
            source = QRectF(self._lake.rect())
            crop = min(source.width(), source.height() * w / max(1, h))
            source.setLeft((source.width() - crop) / 2)
            source.setWidth(crop)
            p.drawPixmap(QRectF(self.rect()), self._lake, source)
        shade = QLinearGradient(0, 0, 0, h)
        shade.setColorAt(0, QColor("#66080e2b"))
        shade.setColorAt(0.4, QColor("#17080e2b"))
        shade.setColorAt(0.62, QColor("#00080e2b"))
        shade.setColorAt(1, QColor("#ad060e24"))
        p.fillRect(self.rect(), shade)
        if self.clock.compact:
            p.fillRect(
                self.rect(), QColor("#79081232" if not self.captions.compact else "#49081232")
            )
        if not self._quiet and not self.clock.isHidden():
            size = max(19, min(48, w * 0.029, h * 0.052))
            p.translate(w * 0.036, h * 0.044 + self.exit.diameter / 2 - size / 2)
            p.setPen(QPen(QColor("#e6e2ff"), size * 0.055))
            p.drawRoundedRect(QRectF(0, 0, size, size), size / 4, size / 4)
            p.setPen(Qt.NoPen)
            for i, alpha in enumerate((255, 190, 190, 120)):
                p.setBrush(QColor(239, 235, 255, alpha))
                x, y = ((0.15 + k * 0.395) * size for k in (i % 2, i // 2))
                p.drawRoundedRect(QRectF(x, y, size * 0.31, size * 0.31), size * 0.07, size * 0.07)
            if w >= 570:
                font = _font(size * 0.8, QFont.DemiBold)
                font.setLetterSpacing(QFont.AbsoluteSpacing, -size * 0.04)
                p.setFont(font)
                p.setPen(Qt.white)
                p.drawText(QPointF(size * 1.33, size * 0.81), "roomkit.")
        p.end()
