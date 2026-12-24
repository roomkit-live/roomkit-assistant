"""System tray icon for the STT dictation service."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from roomkit_assistant.component_installer import quit_app
from roomkit_assistant.icons import svg_icon
from roomkit_assistant.widgets.event_banner import EventBanner

logger = logging.getLogger(__name__)

# Tray icon colours
_COLOR_IDLE = "#AAAAAA"
_COLOR_RECORDING = "#FF4444"

# The roomkit logo for the tray (falls back to microphone SVG if missing)
_LOGO_PATH = Path(__file__).resolve().parent / "assets" / "icon.png"


def _icon_with_dot(base_icon: QIcon, color: str, size: int = 64) -> QIcon:
    """Return *base_icon* with a small coloured dot in the bottom-right corner."""
    pixmap = base_icon.pixmap(size, size)
    if pixmap.isNull():
        return base_icon

    p = QPainter(pixmap)
    try:
        p.setRenderHint(QPainter.Antialiasing)

        dot_d = max(int(size * 0.30), 8)  # dot diameter ~30% of icon
        margin = max(int(size * 0.02), 1)
        x = size - dot_d - margin
        y = size - dot_d - margin

        # White border ring
        p.setPen(QPen(QColor("#FFFFFF"), max(int(dot_d * 0.18), 2)))
        p.setBrush(QColor(color))
        p.drawEllipse(x, y, dot_d, dot_d)
    finally:
        p.end()

    return QIcon(pixmap)


def _has_notification_host() -> bool:
    if not QSystemTrayIcon.isSystemTrayAvailable() or not QSystemTrayIcon.supportsMessages():
        return False
    if sys.platform != "darwin":
        return True
    # The Cocoa plugin advertises message support even when its native
    # notification center is nil, as with Python launched directly via uv.
    try:
        from AppKit import NSUserNotificationCenter

        return NSUserNotificationCenter.defaultUserNotificationCenter() is not None
    except (ImportError, AttributeError):
        return bool(getattr(sys, "frozen", False))


# What a click on an alert opens, and what its local banner calls it.
_DESTINATIONS = {
    "activity": "Open Activity",
    "guests": "Review WhatsApp requests",
    "window": "Show Window",
}


class TrayService(QObject):
    """Manages a ``QSystemTrayIcon`` showing dictation and session status."""

    activity_requested = Signal()
    guests_requested = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._event_banner: EventBanner | None = None
        self._banner_opens = "activity"
        self._message_opens = ""

        self._recording = False
        self._session_active = False

        # --- Icon ---
        if _LOGO_PATH.exists():
            self._icon_idle = QIcon(str(_LOGO_PATH))
        else:
            self._icon_idle = svg_icon("microphone", color=_COLOR_IDLE, size=64)
        self._icon_recording = _icon_with_dot(self._icon_idle, _COLOR_RECORDING)
        self._icon_session = _icon_with_dot(self._icon_idle, "#30D158")

        self._tray = QSystemTrayIcon(self._icon_idle, self)

        # --- Context menu ---
        menu = QMenu()
        self._show_action = QAction("Show Window", menu)
        menu.addAction(self._show_action)
        self._guests = QAction(menu)
        self._guests.setVisible(False)
        self._guests.triggered.connect(self.guests_requested.emit)
        menu.addAction(self._guests)
        menu.addSeparator()
        self._dictate_action = QAction("Start Dictation", menu)
        menu.addAction(self._dictate_action)
        self._log_action = QAction("Show Log", menu)
        menu.addAction(self._log_action)
        menu.addSeparator()
        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(self._quit)
        menu.addAction(quit_action)

        self._tray.setContextMenu(menu)
        self._tray.setToolTip("roomkit assistant — idle")
        if sys.platform != "darwin":  # there a click opens the menu, and only the menu
            self._tray.activated.connect(self._on_activated)
        self._tray.messageClicked.connect(self._on_message_clicked)
        self._tray.show()

    @property
    def show_action(self) -> QAction:
        """Expose the show-window action so ``app.py`` can connect it."""
        return self._show_action

    @property
    def dictate_action(self) -> QAction:
        """Expose the menu action so ``app.py`` can connect it."""
        return self._dictate_action

    @property
    def log_action(self) -> QAction:
        """Expose the log action so ``app.py`` can connect it."""
        return self._log_action

    def _quit(self) -> None:
        if not quit_app():
            self.show_message(
                "roomkit assistant",
                "An install is running: roomkit assistant quits once it is done.",
                QSystemTrayIcon.MessageIcon.Information,
            )

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """Left-click the tray icon to show the main window (Windows, Linux)."""
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._show_action.trigger()

    @Slot(bool)
    def on_session_changed(self, active: bool) -> None:
        """Update the tray icon to reflect voice-assistant session state."""
        self._session_active = active
        self._refresh_icon()

    @Slot(bool)
    def on_recording_changed(self, recording: bool) -> None:
        self._recording = recording
        self._dictate_action.setText("Stop Dictation" if recording else "Start Dictation")
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        """Pick the right icon based on recording and session state."""
        if self._recording:
            self._tray.setIcon(self._icon_recording)
            self._tray.setToolTip("roomkit assistant — dictation recording...")
        elif self._session_active:
            self._tray.setIcon(self._icon_session)
            self._tray.setToolTip("roomkit assistant — session active")
        else:
            self._tray.setIcon(self._icon_idle)
            self._tray.setToolTip("roomkit assistant — idle")

    @Slot(str)
    def on_text_ready(self, text: str) -> None:
        preview = text[:80] + ("…" if len(text) > 80 else "")
        self.show_message(
            "Dictation — copied to clipboard",
            preview,
            QSystemTrayIcon.MessageIcon.Information,
            3000,
        )

    def agent_permission(self, project: str) -> None:
        self.show_message(
            "Coding agent permission",
            f"{project} is waiting for your answer in roomkit assistant.",
        )

    @Slot(str, str, str, str)
    def on_agent_result(self, _room: str, project: str, status: str, _output: str) -> None:
        self.show_message(
            "Coding agent", f"{project} — {status}", QSystemTrayIcon.MessageIcon.Information, 5000
        )

    def show_message(
        self,
        title: str,
        detail: str,
        icon: QSystemTrayIcon.MessageIcon = QSystemTrayIcon.MessageIcon.Information,
        duration: int = 10000,
        *,
        opens: str = "",
    ) -> None:
        # Qt reports a click without a notification ID. Clear the destination
        # whenever dictation, agent updates or another alert replaces it.
        self._message_opens = opens
        self._tray.showMessage(title, detail, icon, duration)

    @Slot()
    def _on_message_clicked(self) -> None:
        opens, self._message_opens = self._message_opens, ""
        if opens == "guests" and self._guests.isVisible():
            self.guests_requested.emit()
        elif opens == "window":
            self._show_action.trigger()

    @Slot()
    def _on_banner_clicked(self) -> None:
        if self._banner_opens == "activity":
            self.activity_requested.emit()
        elif self._banner_opens == "window":
            self._show_action.trigger()
        elif self._guests.isVisible():
            self.guests_requested.emit()

    @Slot(int, bool)
    def on_guest_requests(self, count: int, notify: bool) -> None:
        self._guests.setText(f"WhatsApp requests ({count})")
        self._guests.setVisible(count > 0)
        if not count:
            if self._message_opens == "guests":
                self._message_opens = ""
            if self._banner_opens == "guests" and self._event_banner is not None:
                self._event_banner.dismiss()
        elif notify:
            self._notify(
                "WhatsApp access request", "Review pending requests in Guests.", opens="guests"
            )

    @Slot(str, str)
    def on_event(self, title: str, detail: str) -> None:
        self._notify(title, detail, opens="activity")

    @Slot()
    def on_window_closed(self) -> None:
        self._notify(
            "roomkit assistant is still running",
            "Reopen it from the Dock, or ⌘Q to quit",
            opens="window",
        )

    def _notify(self, title: str, detail: str, *, opens: str) -> None:
        if _has_notification_host():
            logger.info("Event notification requested from the system tray")
            self.show_message(title, detail, duration=5000, opens=opens)
            return
        if self._event_banner is None:
            self._event_banner = EventBanner()
            self._event_banner.activated.connect(self._on_banner_clicked)
        self._banner_opens = opens
        logger.info("Showing local event banner because native notifications are unavailable")
        self._event_banner.present(title, detail, action=_DESTINATIONS[opens])

    @Slot(str)
    def on_error(self, message: str) -> None:
        self.show_message(
            "Dictation Error",
            message,
            QSystemTrayIcon.MessageIcon.Critical,
            4000,
        )

    @Slot(str)
    def on_hotkey_invalid(self, message: str) -> None:
        self.show_message(
            "Shortcut Not Active",
            message,
            QSystemTrayIcon.MessageIcon.Warning,
            6000,
        )

    @Slot()
    def on_permission_required(self) -> None:
        self.show_message(
            "Accessibility Permission Required",
            "Global hotkeys need Accessibility access.\n"
            "Go to System Settings → Privacy & Security → Accessibility "
            "and add this app.",
            QSystemTrayIcon.MessageIcon.Warning,
            6000,
        )
