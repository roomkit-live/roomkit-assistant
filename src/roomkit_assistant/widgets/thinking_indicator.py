"""A quiet, fixed-size waiting animation for replies and checks."""

import math

from PySide6.QtCore import QEvent, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QLabel, QSizePolicy

from roomkit_assistant.theme import colors
from roomkit_assistant.theme_live import bind_theme


class ThinkingIndicator(QLabel):
    """Animate the ellipsis without changing the label or reflowing the chat."""

    def __init__(
        self, text: str = "Thinking", *, inset: int = 24, inherit_style: bool = False
    ) -> None:
        super().__init__(text)
        self._inherit_style = inherit_style
        self.setAccessibleName(text)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setContentsMargins(inset, 2, 30, 2)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)
        bind_theme(self, self._render_theme)

    def _render_theme(self) -> None:
        c = colors()
        self._accent = QColor(c["ACCENT_BRAND"])
        if self._inherit_style:
            return
        self.setStyleSheet(
            f"color: {c['TEXT_SECONDARY']}; font-size: 12px; background: transparent;"
        )

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.isEnabled():
            self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange:
            if self.isVisible() and self.isEnabled():
                self._timer.start()
            else:
                self._timer.stop()

    def _tick(self) -> None:
        self._phase = (self._phase + 1 / 32) % 1
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._accent)
        x = self.contentsRect().right() + 7
        for i in range(3):
            pulse = max(0.0, math.sin(math.tau * (self._phase - i * 0.13))) ** 2
            painter.setOpacity(0.4 + 0.6 * pulse)
            center = QPointF(x + i * 7, self.height() / 2 + 1 - 2.5 * pulse)
            painter.drawEllipse(center, 2.0, 2.0)
        painter.end()
