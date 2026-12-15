"""An outbound call and its final report share a single carousel slot."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QPlainTextEdit, QPushButton, QWidget

from roomkit_assistant.cards.painting import MUTED, Canvas
from roomkit_assistant.cards.panel import Panel
from roomkit_assistant.cards.phone.model import PhoneCard
from roomkit_assistant.icons import svg_icon


class PhoneButton(Panel):
    stop = Signal(object)
    data: PhoneCard
    header_icon = "phone"
    tint = "#30506b"
    color = "#ade9ed"
    private = True

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.action = QPushButton(self)
        self.action.setCursor(Qt.PointingHandCursor)
        self.action.clicked.connect(self._act)
        self.report = QPlainTextEdit(self)
        self.report.setReadOnly(True)
        self.report.setAccessibleName("Call report")
        self.report.setStyleSheet(
            "background: transparent; border: none; color: white; font-size: 15px;"
        )
        self.report.hide()

    def heading(self) -> str:
        return f"Phone  ·  {self.data.service}"

    def summary(self) -> str:
        return f"{self.data.contact}. {self.data.state} {self.data.elapsed()}"

    def display(self, data: PhoneCard) -> None:
        # A press on a previous report must never cancel an incoming update.
        self.action.setDown(False)
        self.report.hide()
        self.report.setPlainText("\n\n".join(filter(None, (data.warning, data.reply))))
        super().display(data)

    def _act(self) -> None:
        if not self.current:
            return
        if self.data.active:
            if self.data.can_stop:
                self.action.setEnabled(False)
                self.stop.emit(self.data)
            return
        self.report.setVisible(self.report.isHidden())
        self.interacted.emit()
        self.present(True)

    def present(self, current: bool) -> None:
        super().present(current)
        call = self.data
        self.dismiss.setVisible(current and not call.active)
        if not current and not self.report.isHidden():
            self.report.hide()
            self.interacted.emit()
        if call.active:
            label = "Hang up" if call.answered_at is not None else "Cancel"
            self.action.setIcon(svg_icon("phone-hang-up", "#ffffff", 36))
        else:
            label = "View report" if self.report.isHidden() else "Back"
            self.action.setIcon(QIcon())
        self.action.setText(label)
        self.action.setAccessibleName(f"{label} · {call.contact}")
        self.action.setVisible(
            current and (call.can_stop if call.active else bool(call.reply or call.warning))
        )
        self.action.setEnabled(True)
        self._layout()

    def _layout(self) -> None:
        super()._layout()
        w, h = self.width(), self.height()
        self.report.setGeometry(round(w * 0.05), round(h * 0.27), round(w * 0.9), round(h * 0.43))
        height = max(28, round(h * 0.195))
        width = max(110, round(w * 0.37))
        self.action.setGeometry((w - width) // 2, round(h * 0.824 - height / 2), width, height)
        size = round(height * 0.56)
        self.action.setIconSize(QSize(size, size))
        live = self.data is not None and self.data.active
        fill, hover = ("#bd3854", "#de4863") if live else ("#25ffffff", "#43ffffff")
        self.action.setStyleSheet(
            f"QPushButton {{ background: {fill}; color: white; font-weight: 600;"
            f"font-size: {max(12, round(height * 0.39))}px; border-radius: {height // 2}px;"
            "border: 1px solid #42ffffff; padding: 0; }"
            f"QPushButton:hover {{ background: {hover}; }}"
            "QPushButton:focus { border-color: white; }"
            "QPushButton:disabled { background: #22ffffff; }"
        )

    def tick(self) -> None:
        self.describe()
        self.update()

    def draw(self, c: Canvas) -> None:
        c.rule(0.25)
        if not self.report.isHidden():
            return
        call = self.data
        elapsed = call.elapsed()
        detail = call.warning or (call.reply if self.current else "")
        center = 0.384 if not self.action.isHidden() or detail else 0.49
        c.text(call.contact, 0.06, center, 0.6 if elapsed else 0.88, 1.48, bold=True)
        if elapsed:
            c.text(elapsed, 0.66, center, 0.28, 1.18, self.color, align=Qt.AlignRight, bold=True)
        color = "#ffb7b9" if call.warning else "#91ead3" if call.status == "answered" else MUTED
        c.text(call.state, 0.06, center + 0.155, 0.88, 1.06, color)
        if detail and not call.active:
            c.text(detail, 0.06, 0.65, 0.88, 0.93, MUTED)
