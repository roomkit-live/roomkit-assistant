"""Optional silent prompts, readable from the other side of a room."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QProgressBar, QVBoxLayout

from .protocol import BLOCK_MS, WARMUP, Condition


class CueWindow(QDialog):
    def __init__(self, phrase: str) -> None:
        super().__init__()
        self.setWindowTitle("RoomKit · Wake word lab")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.setStyleSheet("QDialog {background: #10191f;} QLabel {color:#ecf4f6;}")
        self.resize(860, 480)
        self.phrase = phrase
        layout = QVBoxLayout(self)
        layout.setContentsMargins(48, 40, 48, 38)
        layout.setSpacing(18)

        def label(size: int, color: str) -> QLabel:
            widget = QLabel()
            widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            widget.setTextFormat(Qt.TextFormat.PlainText)
            widget.setStyleSheet(f"font-size:{size}px; font-weight:600; color:{color};")
            layout.addWidget(widget)
            return widget

        self.header = label(19, "#b1c3ce")
        layout.addStretch()
        self.title = label(90, "#ffffff")
        self.action = label(32, "#b1c3ce")
        layout.addStretch()
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(9)
        self.progress.setStyleSheet(
            "QProgressBar {background:#283841; border:0; border-radius:4px;}"
            "QProgressBar::chunk {background:#66dec4; border-radius:4px;}"
        )
        layout.addWidget(self.progress)
        label(16, "#a2b6c1").setText("Local processing    ·    No audio files    ·    Esc to stop")

    def start(self, condition: Condition) -> None:
        self.condition = condition
        self.progress.setRange(0, condition.blocks)
        self.show()
        self.raise_()
        self.tick(0)

    def tick(self, index: int) -> None:
        QApplication.processEvents()
        if not self.isVisible():
            raise KeyboardInterrupt
        c = self.condition
        if index == c.blocks:
            if self.progress.value() != c.blocks:
                self.header.setText("Microphone off")
                self.title.setText("Analyzing…")
                self.action.setText("No more prompts")
                self.progress.setValue(c.blocks)
            return
        if index % 5:
            return
        slot = c.window(index)
        attempt = max(0, min(slot, c.trials))
        self.header.setText(
            f"{c.scenario.upper()}    /    {c.distance.upper()}         {attempt} of {c.trials}"
        )
        speak = 1 <= slot <= c.trials and (index - WARMUP) % c.window_blocks < 100
        until = WARMUP + (max(slot, 0) + 1) * c.window_blocks - index
        seconds = (until * BLOCK_MS + 999) // 1000
        if speak:
            self.title.setText(self.phrase)
            self.action.setText("SAY IT ONCE")
        else:
            self.title.setText("Stay quiet")
            label = "Next prompt" if slot < c.trials else "Finishing"
            self.action.setText(f"{label} in {seconds} s")
        self.title.setStyleSheet(
            f"font-size:90px; font-weight:700; color:{'#66dec4' if speak else '#ecf4f6'};"
        )
        self.progress.setValue(index)
