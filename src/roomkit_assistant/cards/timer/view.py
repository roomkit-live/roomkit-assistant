"""Countdown, progress ring and controls. Timing and commands belong to the controller."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QWidget

from roomkit_assistant.cards.base import CardButton
from roomkit_assistant.cards.timer.model import Timer, clock


class TimerButton(CardButton):
    command = Signal(str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.timer: Timer
        self.seconds = -1
        self._can_toggle = self._can_cancel = False
        self._status = ""
        self.pause_resume = QPushButton(self)
        self.cancel = QPushButton(self)
        self.pause_resume.clicked.connect(
            lambda: self.command.emit("timer_resume" if self.timer.paused else "timer_pause")
        )
        self.cancel.clicked.connect(
            lambda: self.command.emit("timer_cancel" if self.seconds else "dismiss")
        )

    def display(
        self,
        timer: Timer,
        seconds: int,
        *,
        can_toggle: bool,
        can_cancel: bool,
        busy: bool,
        error: str,
    ) -> None:
        self.timer = timer
        self.seconds = seconds
        self._can_toggle = can_toggle and seconds > 0
        self._can_cancel = can_cancel or seconds == 0
        self.color = "#c7c5ff" if timer.paused else "#99eddf" if not seconds else "#a8daff"
        state = "Paused" if timer.paused else "Time’s up" if not seconds else "Timer"
        self._status = error or state
        label = timer.label or f"Timer {timer.id}"
        self.setAccessibleName(f"{self._status}. {label}. {clock(seconds)}")
        self.pause_resume.setText("Resume" if timer.paused else "Pause")
        self.cancel.setText("Cancel" if seconds else "Dismiss")
        for button in (self.pause_resume, self.cancel):
            button.setEnabled(not busy)
            button.setAccessibleName(f"{button.text()} timer. {label}")
            button.setCursor(Qt.PointingHandCursor)
        self.present(self.current)

    def present(self, current: bool) -> None:
        super().present(current)
        self.setCursor(Qt.ArrowCursor if current else Qt.PointingHandCursor)
        self.pause_resume.setVisible(current and self._can_toggle)
        self.cancel.setVisible(current and self._can_cancel)
        self._layout_controls()

    def _layout_controls(self) -> None:
        w, h = self.width(), self.height()
        buttons = [b for b in (self.pause_resume, self.cancel) if not b.isHidden()]
        for i, button in enumerate(buttons):
            width = round(w * (0.233 if len(buttons) > 1 else 0.32))
            height = max(29, round(min(h * 0.19, w * 0.099)))
            button.setGeometry(
                round(w * (0.46 + i * 0.255)), round(h * 0.724 - height / 2), width, height
            )
            if button.property("cardHeight") == height:
                continue
            button.setProperty("cardHeight", height)
            primary = button is self.pause_resume
            fill = "#e0ecff" if primary else "#1fffffff"
            hover = "#ffffff" if primary else "#43ffffff"
            ink = "#1b294b" if primary else "#f1f4ff"
            button.setStyleSheet(
                f"QPushButton {{ color: {ink}; background: {fill}; padding: 0;"
                f"font-size: {max(12, round(height * 0.40))}px; font-weight: 600;"
                f"border-radius: {height // 2}px; border: 1px solid #48ffffff; }}"
                f"QPushButton:hover {{ background: {hover}; }}"
                "QPushButton:focus { border: 2px solid #75cbff; }"
            )

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._layout_controls()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        gradient = QLinearGradient(box.topLeft(), box.bottomRight())
        gradient.setColorAt(0, QColor("#fa384d77"))
        gradient.setColorAt(1, QColor("#f6182143"))
        p.setBrush(gradient)
        border = "#99ffffff" if self.current or self.underMouse() else "#44ffffff"
        p.setPen(QPen(Qt.white, 2) if self.hasFocus() else QPen(QColor(border), 1))
        radius = min(w * 0.07, h * 0.14)
        p.drawRoundedRect(box, radius, radius)

        side = min(w * 0.35, h * 0.74)
        ring = QRectF(0, 0, side, side)
        ring.moveCenter(QPointF(w * 0.233, h * 0.50))
        p.setBrush(Qt.NoBrush)
        pen = QPen(QColor("#30ffffff"), side * 0.047, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        p.drawEllipse(ring)
        pen.setColor(QColor(self.color))
        p.setPen(pen)
        fraction = self.seconds / self.timer.seconds if self.seconds else 1
        p.drawArc(ring, 90 * 16, -round(360 * 16 * fraction))

        font = QFont()
        font.setWeight(QFont.DemiBold)
        font.setPixelSize(round(side * (0.187 if self.seconds >= 3600 else 0.27)))
        p.setFont(font)
        p.setPen(Qt.white)
        p.drawText(ring, Qt.AlignCenter, clock(self.seconds))

        unit = max(11, min(h * 0.081, w * 0.039))
        controls = self.current and (self._can_toggle or self._can_cancel)
        top = 0.232 if controls else 0.39
        for text, y, pixels, color in (
            (f"{self._status}  ·  {clock(self.timer.seconds)}", top, unit, self.color),
            (self.timer.label or f"Timer {self.timer.id}", top + 0.196, unit * 1.56, "#ffffff"),
        ):
            font.setPixelSize(round(pixels))
            p.setFont(font)
            p.setPen(QColor(color))
            area = QRectF(w * 0.46, y * h - pixels, w * 0.49, pixels * 2)
            text = p.fontMetrics().elidedText(text, Qt.ElideRight, round(area.width()))
            p.drawText(area, Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine, text)
        p.end()
