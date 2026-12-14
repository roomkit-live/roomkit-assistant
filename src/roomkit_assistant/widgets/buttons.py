"""Native buttons with a focus border reserved for keyboard navigation."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton

from roomkit_assistant.icons import svg_icon
from roomkit_assistant.theme import colors
from roomkit_assistant.theme_live import bind_theme


class KeyboardButton(QPushButton):
    """Use the keyboardFocus property in QSS instead of a persistent :focus ring."""

    def focusInEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        self._set_keyboard_focus(
            event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        )
        super().focusInEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        self._set_keyboard_focus(False)
        super().focusOutEvent(event)

    def _set_keyboard_focus(self, focused: bool) -> None:
        if self.property("keyboardFocus") is focused:
            return
        self.setProperty("keyboardFocus", focused)
        # Let Qt own the style refresh: manually unpolishing the proxy can
        # invalidate it when the containing surface also changes its QSS.
        self.setStyleSheet(self.styleSheet())
        self.update()


class AssistantModeButton(KeyboardButton):
    """Open the assistant home from the conversation or the Live bar."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(40, 40)
        self.setCursor(Qt.PointingHandCursor)
        self.setIconSize(QSize(20, 20))
        self.setAccessibleName("Assistant mode")
        self.setToolTip("Full-screen assistant (F11)")
        bind_theme(self, self._render_theme)

    def _render_theme(self) -> None:
        c = colors()
        self.setIcon(svg_icon("expand", c["TEXT_SECONDARY"], 20))
        self.setStyleSheet(
            "QPushButton { background: transparent; border: 1px solid transparent;"
            " border-radius: 12px; padding: 0; }"
            f"QPushButton:hover {{ background: {c['BG_SECONDARY']}; }}"
            'QPushButton[keyboardFocus="true"] {'
            f" border-color: {c['ACCENT_BRAND']}; }}"
        )


class ConversationMenuButton(KeyboardButton):
    """The same sidebar shortcut on the welcome screen and during a session."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(40, 40)
        self.setIconSize(QSize(20, 20))
        self.setCursor(Qt.PointingHandCursor)
        self.badge = QLabel(self)
        self.badge.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setFixedHeight(18)
        self.badge.setMinimumWidth(18)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.badge, 0, Qt.AlignTop | Qt.AlignRight)
        self.set_unread(0)
        bind_theme(self, self._render_theme)

    def set_unread(self, count: int) -> None:
        self.badge.setText("99+" if count > 99 else str(count))
        self.badge.setVisible(count > 0)
        label = f"Conversations, {count} new in Activity" if count else "Conversations"
        self.setAccessibleName(label)
        self.setToolTip(label)

    def _render_theme(self) -> None:
        c = colors()
        self.setIcon(svg_icon("sidebar", c["TEXT_SECONDARY"], 20))
        self.setStyleSheet(
            "QPushButton { background: transparent; border: 1px solid transparent;"
            " border-radius: 12px; padding: 0; }"
            f"QPushButton:hover {{ background: {c['BG_SECONDARY']}; }}"
            'QPushButton[keyboardFocus="true"] {'
            f" border-color: {c['ACCENT_BRAND']}; }}"
            f"QLabel {{ background: {c['ACCENT_BRAND']}; color: {c['BG_PRIMARY']};"
            f" border: 1px solid {c['BG_PRIMARY']}; border-radius: 9px;"
            " padding: 0 3px; font-size: 10px; font-weight: 600; }"
        )
