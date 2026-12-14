"""A quiet Live header with session details available on demand."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QSizePolicy,
    QWidget,
)

from roomkit_assistant.desktop_context import BROWSERS, TERMINALS, Sharing
from roomkit_assistant.icons import svg_icon
from roomkit_assistant.theme import colors
from roomkit_assistant.theme_live import bind_theme, themed_style
from roomkit_assistant.widgets.buttons import (
    AssistantModeButton,
    ConversationMenuButton,
    KeyboardButton,
)


class SessionInfoBar(QWidget):
    """Conversation navigation and session details, without extra branding."""

    history_requested = Signal()
    details_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet("SessionInfoBar { background: transparent; }")
        header = QHBoxLayout(self)
        header.setContentsMargins(20, 12, 20, 4)
        header.setSpacing(10)
        self._history = ConversationMenuButton()
        self._history.clicked.connect(self.history_requested.emit)
        header.addWidget(self._history)

        header.addStretch()
        self.stop_sharing = KeyboardButton("Sharing app context  ×")
        self.stop_sharing.setAccessibleName("Stop sharing app context for this session")
        self.stop_sharing.setFixedHeight(28)
        self.stop_sharing.setIconSize(QSize(14, 14))
        self.stop_sharing.setToolTipDuration(15_000)
        self.stop_sharing.setCursor(Qt.PointingHandCursor)
        self.stop_sharing.hide()
        themed_style(
            self.stop_sharing,
            lambda c: (
                f"QPushButton {{ background: {c['BG_SECONDARY']}; color: {c['TEXT_SECONDARY']};"
                " border: 1px solid transparent; border-radius: 14px;"
                " padding: 0 8px; font-size: 11px; font-weight: 500; }"
                f"QPushButton:hover {{ background: {c['BG_TERTIARY']};"
                f" color: {c['TEXT_PRIMARY']}; }}"
                'QPushButton[keyboardFocus="true"] {'
                f" border-color: {c['ACCENT_BRAND']}; }}"
                f"QToolTip {{ background: {c['BG_SECONDARY']}; color: {c['TEXT_PRIMARY']};"
                f" border: 1px solid {c['SEPARATOR']}; padding: 4px; font-size: 12px; }}"
            ),
        )
        header.addWidget(self.stop_sharing)
        self._details_button = KeyboardButton()
        self._details_button.setFixedSize(40, 40)
        self._details_button.setIconSize(QSize(20, 20))
        self._details_button.setCursor(Qt.PointingHandCursor)
        self._details_button.setAccessibleName("Session details")
        self._details_button.setToolTip("Session details")
        themed_style(
            self._details_button,
            lambda c: (
                "QPushButton { background: transparent; border: 1px solid transparent;"
                " border-radius: 14px; padding: 0; }"
                f"QPushButton:hover {{ background: {c['BG_SECONDARY']}; }}"
                'QPushButton[keyboardFocus="true"] {'
                f" border-color: {c['ACCENT_BRAND']}; }}"
            ),
        )
        self._details_button.clicked.connect(self.details_requested.emit)
        bind_theme(self, self._refresh_icon)
        header.addWidget(self._details_button)
        self.assistant = AssistantModeButton()
        header.addWidget(self.assistant)
        self.hide()

    def set_desktop_sharing(self, sharing: Sharing | None) -> None:
        if sharing is None:
            self.stop_sharing.hide()
            return
        browser = any(app in BROWSERS.values() for app in sharing.applications)
        terminal = any(app in TERMINALS.values() for app in sharing.applications)
        lines = ["What your model can receive", "• Which allowed app is active"]
        if browser and sharing.domains:
            lines.append("• The domain of an allowed website")
        if terminal and sharing.terminal_activity:
            lines.append("• Terminal typing activity (last 2 min)")
        if browser and sharing.browser_activity:
            lines.append("• Browser typing activity (last 2 min)")
        hint = "\n".join(lines) + (
            "\n\nThis excludes typed text and screenshots."
            "\nScreen capture is a separate tool."
            "\n\nClick to stop sharing for this session."
        )
        self.stop_sharing.setToolTip(hint)
        self.stop_sharing.setAccessibleDescription(hint)
        self.stop_sharing.show()

    def _refresh_icon(self) -> None:
        self.stop_sharing.setIcon(svg_icon("squares-2x2", colors()["ACCENT_BRAND"], 14))
        self._details_button.setIcon(
            svg_icon("information-circle", colors()["TEXT_SECONDARY"], 20)
        )
