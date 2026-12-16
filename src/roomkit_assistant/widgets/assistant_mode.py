"""Switch between the compact conversation and a full-screen assistant home."""

from __future__ import annotations

from collections.abc import Callable
from time import monotonic
from typing import TYPE_CHECKING

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QKeySequence, QPainterPath, QRegion, QShortcut
from PySide6.QtWidgets import QGridLayout, QPushButton, QSizePolicy, QWidget

from roomkit_assistant.cards.capture.controller import retake
from roomkit_assistant.cards.capture.model import Capture
from roomkit_assistant.cards.follow_up.controller import reviewed
from roomkit_assistant.cards.gallery.model import Gallery
from roomkit_assistant.cards.music.controller import MusicCards
from roomkit_assistant.cards.music.model import MusicCard
from roomkit_assistant.cards.notifications import NotificationCards
from roomkit_assistant.cards.phone.controller import PhoneCards
from roomkit_assistant.cards.phone.model import PhoneCard
from roomkit_assistant.cards.schema import Snapshot
from roomkit_assistant.cards.snapshots import Snapshots
from roomkit_assistant.cards.task.controller import TaskCards
from roomkit_assistant.cards.timer.controller import TimerCards
from roomkit_assistant.cards.tools import CardCommand
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.notifications import Notification, NotificationPage
from roomkit_assistant.settings import load_setting
from roomkit_assistant.tool_catalog import disabled_tools
from roomkit_assistant.wakeword.phrase import split_phrases
from roomkit_assistant.widgets.assistant_home import AssistantHome
from roomkit_assistant.widgets.sliding_panel import SlidingPanel

if TYPE_CHECKING:
    from roomkit_assistant.acp_agents import ACPPermission
    from roomkit_assistant.wakeword.controller import WakeWordController
    from roomkit_assistant.widgets.main_window import MainWindow


class AssistantMode(QWidget):
    """Keep the actual conversation at its original width, including its drawers."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._window = window
        self._compact = QRect()
        self.wake: WakeWordController | None = None
        self._phrase = ""
        self._live_since = monotonic()
        self.home = home = AssistantHome(self)
        home.hide()
        self.tasks = TaskCards(home.carousel)
        self.tasks.counts_changed.connect(home.set_task_counts)
        self.alerts = NotificationCards(home.carousel, window._agent_activity.inbox)
        self.alerts.card.opened.connect(self._open_alert)
        window._agent_activity.inbox.preview_requested.connect(self._preview_alert)
        self.music = MusicCards(home.carousel)
        self.phone = PhoneCards(home.carousel, window._engine)
        self.snapshots = Snapshots(home.carousel, window.follow_ups, window.skill_tasks)
        self.snapshots.checklist_toggled.connect(window._engine.toggle_checklist)
        self.snapshots.home_tapped.connect(window._engine.control_home)
        self.snapshots.follow_up_reviewed.connect(
            lambda card, outcome: reviewed(window._engine, card, outcome)
        )
        self.snapshots.search_reviewed.connect(self._search_reviewed)
        self.snapshots.photo_requested.connect(
            lambda previous: retake(window._engine, self.snapshots, previous)
        )
        window._engine.home_tap_finished.connect(self.snapshots.home_finished)
        self._card_room = window._engine.room_id
        window._engine.card_control = self._card_control
        self.timers = TimerCards(home.carousel, window._engine.timers)
        self._card_settings()
        self._shade = QPushButton(self)
        self._shade.setAccessibleName("Back to assistant")
        self._shade.setToolTip("Back to assistant (Esc)")
        self._shade.setCursor(Qt.PointingHandCursor)
        self._shade.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._shade.setStyleSheet("background: rgba(5, 10, 35, 110); border: none; padding: 0;")
        self._shade.hide()
        self._shade.clicked.connect(self.show_home)
        self._surface = window._surface
        self._surface.setFixedWidth(window.width())
        self._panels = layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._shade, 0, 0)
        layout.addWidget(self._surface, 0, 0, Qt.AlignRight)
        window._agent_activity.closed.connect(self._leave_activity)
        window._header.assistant.clicked.connect(self.show_home)
        window._info_bar.assistant.clicked.connect(self.show_home)
        toggle = QShortcut(QKeySequence(Qt.Key_F11), window)
        toggle.activated.connect(self.toggle)
        home.exit.clicked.connect(window.showNormal)
        home.chat.clicked.connect(self._chat)
        home.options.clicked.connect(self._options)
        home.history.clicked.connect(self._history)
        home.activity.clicked.connect(self._activity)
        home.tasks.clicked.connect(self._active_tasks)
        home.voice.clicked.connect(self._voice)
        home.mic.clicked.connect(window._controls._mute_button.click)
        window._agent_activity.unread_changed.connect(home.set_unread)
        window._agent_activity.tasks_changed.connect(self._tasks_changed)
        self.tasks.details.connect(self._task_details)
        self.tasks.chat.connect(self._chat)
        self.tasks.stop.connect(window._agent_activity.cancel_requested)
        self.tasks.review.connect(self._review)
        window._engine.state_changed.connect(self._session_changed)
        window._engine.card_requested.connect(self._show_card)
        window._engine.media_key_sent.connect(self.music.media_key)
        window._engine.session_notice.connect(self._tasks_changed)
        captions = home.captions
        window._engine.user_speaking.connect(captions.user_speaking)
        window._engine.ai_speaking.connect(captions.ai_speaking)
        window._engine.transcription.connect(captions.transcript)
        window._chat.spoken_caption.connect(captions.reply)
        window._engine.reply_interrupted.connect(captions.interrupt)
        window._engine.reply_talked_over.connect(captions.interrupt)
        window._engine.tool_started.connect(captions.tool_started)
        window._engine.tool_finished.connect(captions.tool_finished)
        window._controls.mute_toggled.connect(captions.set_muted)
        window._controls.mute_toggled.connect(self.refresh)
        window._stt.busy_changed.connect(self.refresh)
        window._engine.desktop_sharing_changed.connect(self.refresh)
        window._vu.level_changed.connect(self._audio)
        window.settings_saved.connect(self._read_phrase)
        window.settings_saved.connect(self._card_settings)
        home._timer.timeout.connect(self._tick)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit_home()

    def _fit_home(self) -> None:
        width = self.width()
        if self._window._agent_activity.return_to_home:
            outline = QPainterPath()
            outline.addRoundedRect(self._surface.rect().toRectF(), 18, 18)
            self._surface.setMask(QRegion(outline.toFillPolygon().toPolygon()))
        elif not self._shade.isHidden():
            width -= self._surface.width()
        self.home.resize(max(0, width), self.height())

    def toggle(self) -> None:
        if self._window.isFullScreen():
            self._window.showNormal()
        else:
            self.show_home()

    def show_home(self) -> None:
        if not self._window.isFullScreen():
            self._compact = self._window.geometry()
            self._window.setMaximumWidth(16777215)  # QWidget's unrestricted maximum
            self._window.showFullScreen()
            return
        for drawer in self._surface.findChildren(SlidingPanel, options=Qt.FindDirectChildrenOnly):
            drawer.dismiss(immediate=True)
        self._leave_activity()
        self._surface.hide()
        self._shade.hide()
        self._fit_home()
        self.home.show_controls(True)
        self._tasks_changed()
        self.home.show()
        self._read_phrase()
        self.home.voice.setFocus()

    def window_state_changed(self) -> None:
        # Native full-screen controls and the tray's showNormal take this path too.
        self._alert_settings()
        if self._window.isFullScreen():
            if self.home.isHidden():
                self.show_home()
        elif not self.home.isHidden():
            self._leave_activity()
            self.snapshots.discard(Capture.id)
            self.home.hide()
            self._shade.hide()
            self._surface.show()
            self._window.setFixedWidth(self._surface.width())
            if self._compact.isValid():
                self._window.setGeometry(self._compact)
                self._compact = QRect()
            self._focus_conversation()

    def escape(self) -> None:
        if self._surface.isHidden():
            self._window.showNormal()
        else:
            self.show_home()

    def _focus_conversation(self) -> None:
        bar = self._window._info_bar
        button = self._window._header.assistant if bar.isHidden() else bar.assistant
        if button.isEnabled():
            button.setFocus()

    def _panel(self) -> None:
        self.home.show_controls(False)
        self._shade.show()
        self._surface.show()
        self._surface.raise_()
        self._panels.activate()
        self._fit_home()
        self._focus_conversation()

    def _chat(self) -> None:
        self._panel()
        self._window._controls.focus_input()

    def _history(self) -> None:
        self._panel()
        self._window._history.show()

    def _home_activity(self, open_view: Callable[[], None]) -> None:
        """Present Activity over the home without sliding it across the chat."""
        board = self._window._agent_activity
        board.return_to_home = self.show_home
        self.home.clock.hide()
        self._panels.setAlignment(self._surface, Qt.AlignHCenter)
        self._surface.setMaximumHeight(680)
        self._panel()
        open_view()
        board.resize_to_parent()

    def _leave_activity(self) -> None:
        # Drafts and approval actions dismiss Activity directly to the conversation.
        board = self._window._agent_activity
        if board.return_to_home is None:
            return
        board.return_to_home = None
        board.inbox.from_card = None
        self.home.clock.show()
        self._surface.clearMask()
        self._panels.setAlignment(self._surface, Qt.AlignRight)
        self._surface.setMaximumHeight(16777215)
        self._panels.activate()
        self._fit_home()

    def _activity(self) -> None:
        self._home_activity(self._window._agent_activity.open_activity)

    def _open_alert(self, event: Notification) -> None:
        self._home_activity(lambda: self._window._agent_activity.open_notification(event))

    def _preview_alert(self, event: Notification) -> None:
        if not self._window.isFullScreen():
            return
        inbox = self._window._agent_activity.inbox
        deck = self.home.carousel
        if deck.selected and deck.cards[deck.selected].priority:
            inbox.message.setText("Review the pending approval before opening another card.")
            return
        self.alerts.show(inbox.notifications(), event, center=True)
        self.home.reveal_cards()
        self.show_home()

    def _active_tasks(self) -> None:
        window = self._window
        if not window._acp_permissions.count() and any(
            task.status == "running" for task in window._agent_activity.task_snapshot()
        ):
            self._home_activity(window._agent_activity.show_active)
        else:
            self._panel()

    def _tick(self) -> None:
        self.tasks.expire()
        self.phone.tick()
        if self._window._engine.state == EngineState.ACTIVE or self.tasks.counts()[0]:
            self._tasks_changed()
        self.refresh()

    def _session_changed(self, state: EngineState) -> None:
        self._alert_settings()
        room = self._window._engine.room_id
        if room != self._card_room or state not in (EngineState.ACTIVE, EngineState.READY):
            self.phone.clear()
        if room != self._card_room:
            self.snapshots.clear()
            self._card_room = room
        if state not in (EngineState.ACTIVE, EngineState.READY):
            self.snapshots.clear(private_only=True)
        if state == EngineState.CONNECTING:
            self._live_since = monotonic()
        if state == EngineState.ACTIVE:
            self.timers.configure(self._window._engine.disabled_tools)
        self.home.set_live(state == EngineState.ACTIVE and not self._window._engine.is_text)
        self._tasks_changed()
        self.refresh()

    def _card_control(self, command: CardCommand) -> dict:
        if self._card_room != self._window._engine.room_id:
            raise ValueError("Card belongs to another conversation")
        if command.kind == "music":
            result = self.music.control(command.action, self._window._engine.disabled_tools)
        else:
            result = self.snapshots.control(command)
        if result["display"] == "hidden":
            if not self._window.isFullScreen():
                result["hint"] = "Press F11 to open Assistant mode."
            elif not self.home.isEnabled():
                result["hint"] = "Close the conversation panel to see cards."
            else:
                result["hint"] = "Tap the clock to reveal hidden cards."
        return result

    def _search_reviewed(self, card, outcome, report) -> None:
        if report is not None:
            self._window._chat.show_check(report)
        reviewed(self._window._engine, card, outcome, report)

    def _show_card(
        self, card: MusicCard | PhoneCard | Snapshot | Gallery | NotificationPage
    ) -> None:
        engine = self._window._engine
        if engine.in_call or "show_card" in engine.disabled_tools:
            return
        if isinstance(card, Capture) and not self._window.isFullScreen():
            return
        if isinstance(card, NotificationPage):
            self.alerts.show(list(card.events), card.events[0], center=True)
        elif isinstance(card, PhoneCard):
            self.phone.show(card)
        elif isinstance(card, MusicCard):
            self.music.show(card, engine.disabled_tools)
        elif engine.state in (EngineState.ACTIVE, EngineState.READY):
            self.snapshots.show(card)
            if (
                isinstance(card, Snapshot)
                and card.kind in ("follow_up", "skill_task")
                and not self._window.isFullScreen()
            ):
                self.snapshots.review_follow_up(card.kind)

    def _alert_settings(self) -> None:
        engine = self._window._engine
        enabled = self._alerts_on and not engine.in_call and not engine._event_started
        self.alerts.enable(enabled)
        self._window._agent_activity.inbox.set_cards_enabled(
            enabled and self._window.isFullScreen()
        )

    def _card_settings(self) -> None:
        off = disabled_tools({"disabled_tools": load_setting("disabled_tools")})
        self._alerts_on = "show_card" not in off
        self._alert_settings()
        self.timers.configure(off)
        self.phone.clear()
        if "show_card" in off:
            self.snapshots.clear()
        elif "manage_checklist" in off:
            self.snapshots.discard("checklist")
        if "manage_recipe" in off:
            self.snapshots.discard("recipe")
        self.snapshots.discard("follow_up")
        self.snapshots.discard("skill_task")
        self.snapshots.discard("home")
        self.snapshots.discard(Capture.id)
        if "show_card" in off or "media_control" in off:
            self.music.hide()

    async def shutdown(self) -> None:
        self._window._engine.card_control = None
        self.music.hide()
        self.phone.clear()
        self.snapshots.clear()
        await self.timers.shutdown()

    def _tasks_changed(self) -> None:
        window = self._window
        engine = window._engine
        self.tasks.set_tasks(
            window._agent_activity.task_snapshot(),
            [card.request for card in window._acp_permissions.pending()],
            engine.task_updates(self._live_since),
        )

    def _task_details(self, task_id: str) -> None:
        self._home_activity(lambda: self._window._agent_activity.show_task(task_id))

    def _review(self, request: ACPPermission) -> None:
        permissions = self._window._acp_permissions
        for card in permissions.pending():
            if card.request is request:
                self._panel()
                permissions.setCurrentWidget(card)
                card.setFocus()
                return

    def _options(self) -> None:
        window = self._window
        if not window._info_bar.stop_sharing.isHidden():
            window._engine.stop_desktop_sharing()
        elif window._engine.state == EngineState.ACTIVE:
            self._panel()
            window._show_session_details()
        elif not window._history.busy:
            window._open_settings()

    def _read_phrase(self) -> None:
        phrases = split_phrases(load_setting("wakeword_phrases") or "")
        self._phrase = phrases[0] if phrases else ""
        self.refresh()

    def _voice(self) -> None:
        window = self._window
        if window._engine.state in (EngineState.IDLE, EngineState.ERROR, EngineState.READY):
            window._on_start()
            if not window._start_pending:
                self._chat()  # The conversation explains why startup was refused.
        elif not window._engine.is_text:
            window._on_stop()

    def _audio(self, level: float) -> None:
        voice = self.home.voice
        if voice.isVisible() and abs(level - voice.level) > 0.01:
            voice.level = level
            voice.update()

    def refresh(self) -> None:
        home = self.home
        if home.isHidden():
            return
        window = self._window
        engine = window._engine
        state = engine.state
        idle = state in (EngineState.IDLE, EngineState.ERROR, EngineState.READY)
        live = state == EngineState.ACTIVE and not engine.is_text
        muted = live and window._controls._mute_button.isChecked()
        listening = idle and self.wake is not None and self.wake.listening
        status, action = "Standby", "Start Live"
        if state == EngineState.STOPPING:
            status, action = "Ending", "Ending…"
        elif window._stt.busy:
            status, action = "Dictation", "Dictating…"
        elif not idle and engine.is_text:
            status, action = "Chat", "Replying…"
        elif state == EngineState.CONNECTING:
            status, action = "Connecting", "Cancel"
        elif live:
            status, action = "Mic muted" if muted else "Mic on", "End Live"
            if engine.in_call:
                status = "Muted for AI" if muted else "In a call"
        elif state == EngineState.ERROR:
            status, action = "Check chat", "Retry Live"
        elif listening:
            status = (
                f"Listening for “{self._phrase}”" if self._phrase else "Listening for wake word"
            )
        home.mic.indicator = "#ffbc93" if muted else "#85ffda" if live or listening else "#ffffff"
        home.mic.describe("microphone-slash" if muted else "microphone", status)
        home.mic.setEnabled(live)
        if live:
            hint = window._controls._mute_button.accessibleName()
            home.mic.setAccessibleName(hint)
            home.mic.setToolTip(hint)
        home.voice.setEnabled(
            not window._stt.busy
            and (
                idle
                or (not engine.is_text and state in (EngineState.CONNECTING, EngineState.ACTIVE))
            )
        )
        if not live:
            home.voice.level = 0
        home.voice.describe("orb", action)
        sharing = not window._info_bar.stop_sharing.isHidden()
        if sharing:
            home.options.describe("x-mark", "Stop sharing")
        elif state == EngineState.ACTIVE:
            home.options.describe("information-circle", "Session")
        else:
            home.options.describe("cog-6-tooth", "Settings")
        home.options.setEnabled(sharing or state == EngineState.ACTIVE or not window._history.busy)
