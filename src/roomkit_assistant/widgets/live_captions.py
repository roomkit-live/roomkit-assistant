"""One short-lived Live turn on the assistant home, paced by the chat's spoken reply."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import QWidget

from roomkit_assistant.audio_cues import without_cues
from roomkit_assistant.tool_events import ToolCall, ToolResult
from roomkit_assistant.widgets.tool_activity import tool_title

_WAIT_FOR_REPLY_MS = 12000
_KEEP_REPLY_MS = 5000
_WAIT_FOR_SPEECH_MS = 1500


def _plain(text: str) -> str:
    # Only the most recent few lines can fit, even on a large monitor.
    return " ".join(text[-1000:].split())


class LiveCaptions(QWidget):
    """Project speech, tool and playback events without owning a second playback clock."""

    content_changed = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.active = False
        self.compact = False
        self.in_turn = False
        self.status = self.text = self.context = ""
        self._heard = self._answer = ""
        self._muted = self._user = self._speaking = self._waiting = False
        self._tools: dict[str, str] = {}
        self._last_tool = ""
        self._feedback = QTimer(self)
        self._feedback.setSingleShot(True)
        self._feedback.timeout.connect(self._render)
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.timeout.connect(self._clear_turn)
        self._pulse = QTimer(self)
        self._pulse.setInterval(50)
        self._pulse.timeout.connect(self._tick)
        self._phase = 0.0
        self.hide()

    def set_live(self, active: bool) -> None:
        if self.active == active:
            return
        self.active = active
        self._muted = False
        self._tools.clear()
        self._feedback.stop()
        self._last_tool = ""
        self._clear_turn()

    def _clear_turn(self) -> None:
        self._settle.stop()
        self._heard = self._answer = ""
        self._user = self._speaking = self._waiting = False
        self._render()

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        if muted and self._user:
            self._user = False
            self._heard = ""
            if not self._answer:
                self._settle.stop()
        self._render()

    def user_speaking(self, speaking: bool) -> None:
        if not self.active or self._muted:
            return
        if speaking:
            self._settle.stop()
            self._feedback.stop()
            self._heard = ""
            if not self._speaking:
                self._answer = ""
            self._waiting = False
        elif self._user:
            self._waiting = bool(self._heard) and not self._speaking
            if not self._speaking:
                self._settle.start(_WAIT_FOR_REPLY_MS if self._waiting else _WAIT_FOR_SPEECH_MS)
        self._user = speaking
        self._render()

    def transcript(self, text: str, role: str, final: bool, speaker: str) -> None:
        # Assistant transcripts can run far ahead of playback. Only the chat's
        # paced captions below may supply words for that side of the exchange.
        if not self.active or role == "assistant":
            return
        if role != "user" or speaker == "Mixed call audio":
            # Diarization can reclassify an existing partial at the final.
            self._heard = ""
            self._user = self._waiting = False
            if not self._answer:
                self._settle.stop()
        elif not self._muted:
            self._heard = _plain(text)
            self._user = not final
            self._waiting = final and bool(self._heard) and not self._speaking
            if not self._speaking:
                self._answer = ""
                # A listening policy can deliberately leave a turn unanswered.
                self._settle.start(_WAIT_FOR_REPLY_MS)
        self._render()

    def ai_speaking(self, speaking: bool) -> None:
        if not self.active:
            return
        if speaking:
            if not self._speaking:
                # Playback can start before the provider finalizes the question.
                self._user = False
            self._settle.stop()
            self._waiting = False
        elif not self._waiting and not self._settle.isActive():
            self._settle.start(_WAIT_FOR_REPLY_MS if self._user else _KEEP_REPLY_MS)
        self._speaking = speaking
        self._render()

    def reply(self, words: str) -> None:
        if not self.active:
            return
        self._answer = without_cues(_plain(words))
        self._waiting = False
        if not self._speaking:
            self._settle.start(_KEEP_REPLY_MS)
        self._render()

    def interrupt(self) -> None:
        if not self.active:
            return
        self._speaking = self._waiting = False
        self._answer = ""
        if not self._user:
            self._heard = ""
        self._settle.start(_WAIT_FOR_REPLY_MS if self._user else _WAIT_FOR_SPEECH_MS)
        self._render()

    def tool_started(self, call: ToolCall) -> None:
        # Showing a result is already visible. Keep the actual action in the caption.
        if self.active and call.name != "show_card":
            if self._waiting:
                self._settle.stop()
            self._tools[call.id] = tool_title(call.name)
            self._render()

    def tool_finished(self, result: ToolResult) -> None:
        title = self._tools.pop(result.call_id, None)
        if title is None:
            return
        if not self._tools:
            # Local tools may start and finish within a single frame.
            outcome = {"completed": "Done", "failed": "Failed", "cancelled": "Stopped"}
            self._last_tool = f"{title} · {outcome[result.status]}"
            self._feedback.start(1400)
            if not (self._user or self._speaking or self._answer):
                self._waiting = True
                self._settle.start(_WAIT_FOR_REPLY_MS)
        self._render()

    def _render(self) -> None:
        text = self._heard
        context = ""
        if self._user:
            status = "Listening"
        elif self._answer:
            status = "Speaking" if self._speaking else "RoomKit"
            text, context = self._answer, self._heard
        elif self._waiting:
            status = "Thinking"
        elif self._speaking:
            status = "Responding"
        else:
            status = "Mic muted" if self._muted else "Listening"
        if self._tools:
            status = next(reversed(self._tools.values()))
            if len(self._tools) > 1:
                status += f"  +{len(self._tools) - 1}"
        elif self._feedback.isActive():
            status = self._last_tool
        if not self.active:
            status = text = context = ""
        self.status, self.text, self.context = status, text, context
        self.setAccessibleName(" · ".join(part for part in (status, text) if part))
        self._animate()
        # Keep the clock in the header between a cut and the next partial.
        # A speech detector waking up alone should leave the big clock in place.
        in_turn = bool(text) or (self.in_turn and (self._user or self._settle.isActive()))
        if self.in_turn != in_turn:
            self.in_turn = in_turn
            self.content_changed.emit()
        self.update()

    def _animate(self) -> None:
        if self.isVisible() and (self._tools or self.status in ("Thinking", "Responding")):
            if not self._pulse.isActive():
                self._pulse.start()
        else:
            self._pulse.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        self._animate()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._pulse.stop()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.045) % 1
        self.update(0, 0, self.width(), min(self.height(), 90))

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        unit = max(13, min(w * 0.024, self.window().height() * 0.025, 32))
        pill = self._status(p, unit)
        if self.text and event.rect().bottom() > pill:
            top = pill + unit * (0.4 if self.compact else 1.2)
            context = self.context if not self.compact else ""
            room = h - top - (unit * 2.4 if context else 0)
            size = (
                min(w * 0.065, unit * 2.0, room * 0.34)
                if self.compact
                else min(w * 0.065, unit * 2.4, room * 0.22)
            )
            font = QFont()
            font.setPixelSize(max(15, round(size)))
            font.setWeight(QFont.Medium)
            font.setLetterSpacing(QFont.AbsoluteSpacing, -size * 0.018)
            layout = QTextLayout(self.text, font)
            option = QTextOption()
            option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
            option.setAlignment(Qt.AlignHCenter)
            layout.setTextOption(option)
            layout.beginLayout()
            lines = []
            while (line := layout.createLine()).isValid():
                line.setLineWidth(w)
                lines.append(line)
            layout.endLayout()
            if lines:
                step = lines[-1].height() * 1.06
                count = max(1, min(4 if self.compact else 5, int(room / step)))
                for line in lines[-count:]:
                    p.setPen(QColor("#70222c4d"))
                    line.draw(p, QPointF(0, top + 2))
                    p.setPen(Qt.white)
                    line.draw(p, QPointF(0, top))
                    top += step
            if context:
                font.setPixelSize(round(unit * 1.1))
                font.setWeight(QFont.Normal)
                font.setLetterSpacing(QFont.AbsoluteSpacing, 0)
                p.setFont(font)
                p.setPen(QColor("#e2e6fc"))
                short = p.fontMetrics().elidedText(context, Qt.ElideRight, w)
                p.drawText(QRectF(0, top + unit * 0.6, w, unit * 1.7), Qt.AlignCenter, short)
        p.end()

    def _status(self, p: QPainter, size: float) -> float:
        font = QFont()
        font.setPixelSize(round(size))
        font.setWeight(QFont.Medium)
        p.setFont(font)
        metrics = p.fontMetrics()
        label = metrics.elidedText(
            self.status, Qt.ElideRight, max(1, round(self.width() - 4 * size))
        )
        width = metrics.horizontalAdvance(label) + 3.65 * size
        height = size * 2.15
        x = (self.width() - width) / 2
        p.setPen(QPen(QColor("#55e6eaff"), 1))
        p.setBrush(QColor("#bd1b264e"))
        p.drawRoundedRect(QRectF(x, 1, width, height), height / 2, height / 2)
        p.setPen(Qt.white)
        p.drawText(
            QRectF(x + size * 2.65, 1, width, height), Qt.AlignLeft | Qt.AlignVCenter, label
        )
        p.setPen(Qt.NoPen)
        y = height / 2 + 1
        if self._pulse.isActive():
            p.setBrush(QColor("#d4d1ff"))
            for i in range(3):
                lift = max(0, math.sin(math.tau * (self._phase - i * 0.14)))
                point = QPointF(x + size * (1 + 0.43 * i), y - size * 0.26 * lift)
                p.drawEllipse(point, size * 0.14, size * 0.14)
        else:
            color = (
                "#ffbc93"
                if self._muted
                else "#85ffda"
                if self.status == "Listening"
                else "#dddfff"
            )
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(x + size * 1.55, y), size * 0.24, size * 0.24)
        return height + 2
