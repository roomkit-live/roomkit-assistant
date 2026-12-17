"""Short-lived local alert for event sources when there is no notification host."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QIcon
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from roomkit_assistant.icons import svg_icon
from roomkit_assistant.theme_live import bind_theme
from roomkit_assistant.widgets.settings.style import settings_colors


class EventBanner(QWidget):
    """One non-activating banner with a destination supplied by the tray."""

    activated = Signal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setWindowTitle("roomkit assistant")
        self.setFixedSize(348, 82)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.dismiss)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.open_activity = QPushButton()
        self.open_activity.setFixedSize(self.size())
        self.open_activity.setObjectName("eventAlert")
        self.open_activity.clicked.connect(self._open)
        layout.addWidget(self.open_activity)
        row = QHBoxLayout(self.open_activity)
        row.setContentsMargins(14, 10, 10, 10)
        row.setSpacing(10)
        icon = QLabel()
        icon.setFixedSize(32, 32)
        logo = Path(__file__).resolve().parents[1] / "assets" / "logo.svg"
        icon.setPixmap(QIcon(str(logo)).pixmap(32, 32))
        row.addWidget(icon)
        copy = QVBoxLayout()
        copy.setSpacing(4)
        copy.setAlignment(Qt.AlignVCenter)
        self.title = QLabel()
        self.title.setObjectName("eventTitle")
        self.detail = QLabel()
        for label in (self.title, self.detail):
            label.setTextFormat(Qt.PlainText)
            label.setFixedWidth(241)
            copy.addWidget(label)
        row.addLayout(copy, 1)
        for child in (icon, self.title, self.detail):
            child.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.close_button = QPushButton()
        self.close_button.setFixedSize(24, 24)
        self.close_button.setAccessibleName("Dismiss notification")
        self.close_button.clicked.connect(self.dismiss)
        row.addWidget(self.close_button, 0, Qt.AlignTop)
        for button in (self.open_activity, self.close_button):
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
        bind_theme(self, self._render_theme)

    def present(self, title: str, detail: str, *, action: str = "Open Activity") -> None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        self.ensurePolished()
        area = screen.availableGeometry()
        self.move(area.right() - self.width() - 15, area.top() + 16)
        for label, text in ((self.title, title), (self.detail, detail)):
            label.setText(label.fontMetrics().elidedText(text, Qt.ElideMiddle, label.width()))
        self.open_activity.setAccessibleName(f"{title}. {detail}. {action}")
        self.show()
        self.timer.start()

    def _open(self) -> None:
        self.dismiss()
        self.activated.emit()

    def dismiss(self) -> None:
        self.timer.stop()
        self.hide()
        self.title.clear()
        self.detail.clear()
        self.open_activity.setAccessibleName("Open Activity")

    def _render_theme(self) -> None:
        c = settings_colors()
        self.close_button.setIcon(svg_icon("x-mark", c["muted"], 14))
        self.close_button.setIconSize(QSize(14, 14))
        self.setStyleSheet(
            "QPushButton { padding: 0; background: transparent; border: none; }"
            f"QPushButton#eventAlert {{ background: {c['surface']}; border-radius: 14px;"
            f"border: 1px solid {c['outline']}; }}"
            f"QPushButton#eventAlert:hover {{ border-color: {c['accent']}; }}"
            f"QLabel {{ background: transparent; color: {c['muted']}; font-size: 13px; }}"
            f"QLabel#eventTitle {{ color: {c['text']}; font-weight: 600; }}"
        )
