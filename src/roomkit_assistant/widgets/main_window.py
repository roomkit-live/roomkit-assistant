"""Main window assembling all panels and wiring signals."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
)

from roomkit_assistant import desktop_profiles
from roomkit_assistant.alert_delivery import AlertDelivery
from roomkit_assistant.automations import DEVICE, DOWNLOAD, FOLDER
from roomkit_assistant.call_mode import CallRelay
from roomkit_assistant.component_installer import busy_reason
from roomkit_assistant.conversation_tasks import ConversationTask, TaskEvent
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.event_sources import LIVE_ROOM, EventSources, Observation, SourceRule
from roomkit_assistant.event_voice import result_opening, silent_reason
from roomkit_assistant.follow_ups.model import FollowUp
from roomkit_assistant.follow_ups.service import FollowUps
from roomkit_assistant.follow_ups.store import SQLiteFollowUpStore
from roomkit_assistant.notifications import Notification, NotificationHistory
from roomkit_assistant.paths import data_dir
from roomkit_assistant.providers.llamacpp import release_unused
from roomkit_assistant.settings import load_setting, load_settings
from roomkit_assistant.skill_tasks.service import SkillTasks
from roomkit_assistant.skill_tasks.store import TaskStore
from roomkit_assistant.stt_engine import STTEngine
from roomkit_assistant.text_chat import (
    CONFIGURATION_HINT,
    image_chat_unavailable,
    text_chat_unavailable,
)
from roomkit_assistant.update_check import update_service
from roomkit_assistant.whatsapp_chat import chat_service
from roomkit_assistant.widgets.acp_permission import ACPPermissions
from roomkit_assistant.widgets.agent_activity import AgentActivity, AgentActivityButton
from roomkit_assistant.widgets.agent_result import SummaryIndicator
from roomkit_assistant.widgets.assistant_mode import AssistantMode
from roomkit_assistant.widgets.automations import Automations
from roomkit_assistant.widgets.chat_view import ChatView
from roomkit_assistant.widgets.composer_dictation import ComposerDictation
from roomkit_assistant.widgets.conversation_composer import ConversationComposer
from roomkit_assistant.widgets.conversation_history import ConversationHistory
from roomkit_assistant.widgets.conversation_home import ConversationHeader, ConversationSurface
from roomkit_assistant.widgets.interactive_view import InteractiveView
from roomkit_assistant.widgets.session_drawer import SessionDrawer
from roomkit_assistant.widgets.session_info import SessionInfoBar
from roomkit_assistant.widgets.session_loading import SessionLoading
from roomkit_assistant.widgets.settings import SettingsPanel
from roomkit_assistant.widgets.skill_approval_dialog import show_skill_approval
from roomkit_assistant.widgets.tool_activity_controller import ToolActivityController
from roomkit_assistant.widgets.update_notice import UpdateNotice
from roomkit_assistant.widgets.voice_name_dialog import ask_voice_name
from roomkit_assistant.widgets.vu_meter import VUMeter
from roomkit_assistant.widgets.workspace_approval import show_approval

logger = logging.getLogger(__name__)

# What runs beside the session gets this long to close at quit. The session, whose
# MCP servers alone may take 15 s, needs the rest of app._SHUTDOWN_TIMEOUT.
_SERVICES_TIMEOUT = 4.0


class MainWindow(QMainWindow):
    settings_saved = Signal()
    settings_opened = Signal()  # paired with settings_saved, emitted on close
    session_active_changed = Signal(bool)
    no_session_opened = Signal()  # a start was refused, dropped or failed
    closed = Signal()  # by the user, or as the app quits

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("roomkit assistant")
        self.setFixedWidth(420)
        self.setMinimumHeight(600)
        self.resize(420, 740)

        self._engine = Engine(self)
        self._stt = STTEngine(self)
        # Join a call: the user's voice in the call, sessions or not, while a call records
        # from roomkit microphone; polled, so joining or leaving the call is noticed.
        self._call_relay = CallRelay()
        self._engine.set_call_relay(self._call_relay)
        self._call_relay.apply(load_settings())
        self._call_poll = QTimer(self)
        self._call_poll.setInterval(1000)
        self._call_poll.timeout.connect(self._call_relay.poll)
        self._call_poll.start()

        self._surface = ConversationSurface(self)
        central = self._surface
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._header = ConversationHeader()
        root.addWidget(self._header)
        self._update_notice = UpdateNotice(central)  # parented: never a window of its own
        root.addWidget(self._update_notice)

        # ── Session info bar ──
        self._info_bar = SessionInfoBar()
        root.addWidget(self._info_bar)

        # ── Chat ──
        self._chat = ChatView()
        self._loading = SessionLoading()
        self._conversation_stack = QStackedWidget()
        self._conversation_stack.setStyleSheet("background: transparent;")
        self._conversation_stack.addWidget(self._chat)
        self._conversation_stack.addWidget(self._loading)
        root.addWidget(self._conversation_stack, 1)
        # No native handle anywhere in the chat: Qt 6's QWebEngineView renders
        # through a QQuickWidget, which stops rendering correctly once it or
        # an ancestor has one (QTBUG-40765).  The chat container was made
        # native here for Qt 5's native web view; on macOS that left MCP Apps
        # in native child views inside the scroll area, and the conversation
        # area showed blank or a shifted copy of the window mid-session.

        self._interactive = InteractiveView()
        root.addWidget(self._interactive)
        self._interactive.immersive_changed.connect(self._conversation_stack.setHidden)
        self._engine.present_view = self._interactive.present
        self._interactive.dismissed.connect(self._engine.dismiss_view)
        self._interactive.submitted.connect(self._answer_view)
        self._engine.view_reply.connect(
            lambda text, summary: self._on_send(text, view_summary=summary)
        )

        # ── VU Meter ──
        self._vu = VUMeter()
        self._vu.hide()  # audio feedback only occupies space during Live
        self._meter_row = QHBoxLayout()
        self._meter_row.addWidget(self._vu)
        root.addLayout(self._meter_row)
        self._interactive.voice_meter_changed.connect(self._place_voice_meter)

        # ── Composer ──
        self._summary_indicator = SummaryIndicator()
        self._activity_link = AgentActivityButton()
        self._acp_permissions = ACPPermissions()
        self._controls = ConversationComposer(
            above_input=(self._activity_link, self._summary_indicator, self._acp_permissions)
        )
        root.addWidget(self._controls)
        self._start_pending = False
        self.audio_starting = False
        self._closed = False
        self._request_task: asyncio.Future | None = None
        self._history = ConversationHistory(self)
        self.event_sources = EventSources(self._engine, self._history.can_record, self._event_task)
        self.event_sources.recorded.connect(self._history.record_event)
        self.settings_saved.connect(self.event_sources.apply)
        self.whatsapp_chat = chat_service()
        self.settings_saved.connect(self.whatsapp_chat.apply)
        self._agent_activity = AgentActivity(central, self._acp_permissions, self._activity_link)
        tasks = self._engine.conversation_tasks
        self._engine.voice_task_tool.store_for_room = self._history.voice_store
        self._engine.load_checklist = self._history.load_checklist
        self._engine.save_checklist = self._history.save_checklist
        self._announcements: dict[str, tuple[SourceRule, int, bool]] = {}
        tasks.updated.connect(self._agent_activity.update_task)
        tasks.updated.connect(self._announce_result)
        tasks.completed.connect(self._history.assistant_followup)
        self.settings_saved.connect(tasks.settings_changed)
        self._agent_activity.new_task.clicked.connect(self._new_task)
        self._agent_activity.form.run.clicked.connect(self._run_task)
        self._agent_activity.cancel_requested.connect(tasks.cancel)
        watches = SQLiteFollowUpStore(data_dir() / "follow-ups.sqlite3")
        self.follow_ups = FollowUps(watches)
        self._engine.follow_ups = self.follow_ups
        self.settings_saved.connect(self.follow_ups.pause_disabled)
        self._alerts = AlertDelivery(self._engine, self._silent_event_reason)
        self._alerts.desktop.connect(self.event_sources.notification.emit)
        self._alerts.status.connect(self._agent_activity.inbox.delivery_status)
        self.follow_ups.matched.connect(self._follow_up_matched)
        self.follow_ups.failed.connect(
            lambda text: self.event_sources.notification.emit("Follow-ups", text)
        )
        searches = TaskStore(data_dir() / "skill-tasks.sqlite3")
        self.skill_tasks = SkillTasks(searches)
        self._engine.notifications = NotificationHistory(watches, searches)
        self._engine.skill_tasks = self.skill_tasks
        self.settings_saved.connect(self.skill_tasks.settings_changed)
        self.skill_tasks.digest.connect(self._search_digest)
        self.skill_tasks.failed.connect(
            lambda text: self.event_sources.notification.emit("Scheduled skills", text)
        )
        self.skill_tasks.approval_requested.connect(self._agent_activity.request_tool)
        self._automations = Automations(
            central, self._saved_rooms, self.follow_ups, self.skill_tasks
        )
        self._automations.saved.connect(self.event_sources.apply)
        drawer = self._history.drawer
        activity = self._agent_activity
        drawer.activity_requested.connect(lambda: activity.open_activity(origin=drawer._activity))
        drawer.automations_requested.connect(
            lambda: self._automations.open_rules(origin=drawer._automations)
        )
        inbox = activity.inbox
        self.event_sources.observed.connect(inbox.receive)
        for target in (drawer, self._header._history, self._info_bar._history):
            activity.unread_changed.connect(target.set_unread)
        inbox.edit_requested.connect(
            lambda event: self._automations.open_rules(
                event.channel, origin=inbox.edit, watch_id=event.watch_id
            )
        )
        inbox.draft_requested.connect(self._draft_event)
        activity.new_rule.clicked.connect(
            lambda: self._automations.open_rules(new=True, origin=activity.new_rule)
        )
        self._session_drawer = SessionDrawer(self._surface)
        self._header.history_requested.connect(self._history.show)
        self._info_bar.history_requested.connect(self._history.show)
        self._info_bar.stop_sharing.clicked.connect(self._engine.stop_desktop_sharing)
        self._engine.desktop_sharing_changed.connect(self._on_desktop_sharing)
        self._info_bar.details_requested.connect(self._show_session_details)
        self._header.details_requested.connect(self._show_session_details)

        # ── Signals ──
        self._controls.start_requested.connect(self._on_start)
        self._controls.send_requested.connect(self._on_send)
        self._controls.images_shared.connect(self._on_images_shared)
        self._controls.stop_requested.connect(self._on_stop)
        self._controls.mute_toggled.connect(self._engine.set_mic_muted)
        self._controls.mute_toggled.connect(self._vu.set_muted)
        self._controls.call_mute_toggled.connect(self._call_relay.set_muted)
        self._history.drawer.settings_requested.connect(self._open_settings)

        self._engine.state_changed.connect(self._on_state_changed)
        self._engine.state_changed.connect(self._follow_session_for_updates)
        self._engine.transcription.connect(self._on_transcription)
        self._engine.user_transcript_pending.connect(self._chat.reserve_user_turn)
        self._engine.text_reply_stopped.connect(self._chat.stop_text_reply)
        self._engine.mic_audio_level.connect(self._vu.set_mic_level)
        self._engine.speaker_audio_level.connect(self._vu.set_speaker_level)
        self._engine.ai_speaking.connect(self._interactive.voice_speaking)
        self._engine.voice_turn_finished.connect(self._interactive.finish_voice_turn)
        self._engine.reply_interrupted.connect(self._on_reply_interrupted)
        self._engine.reply_talked_over.connect(self._on_reply_talked_over)
        self._engine.error_occurred.connect(self._on_error)
        # The engine logged it already, as what it is: a backend not installed.
        self._engine.component_missing.connect(
            lambda feature, _msg: self._chat.add_install_offer(feature)
        )
        # Likewise a key not entered yet: said in the chat, not logged again.
        self._engine.key_missing.connect(self._chat.add_error)
        self._tool_activity = ToolActivityController(self._engine, self._chat, self._history)
        self._engine.images_shown.connect(self._on_images_shown)
        self._engine.mcp_status.connect(self._on_mcp_status)
        self._engine.session_notice.connect(self._chat.add_info)
        self._engine.loading_status.connect(self._on_loading_status)
        self._engine.session_info.connect(self._on_session_info)
        self._engine.session_cost.connect(self._on_session_cost)
        self._engine.attitude_changed.connect(self._on_attitude_changed)
        self._engine.speaker_named.connect(self._chat.name_voice)
        self._engine.skill_approval_requested.connect(
            lambda approval: show_skill_approval(self, approval)
        )
        self._engine.workspace_approval_requested.connect(
            lambda approval: (
                self._agent_activity.request_tool(approval)
                if approval.background
                else show_approval(self, approval)
            )
        )
        self._engine.acp_permission.connect(self._acp_permissions.ask)
        self._engine.acp_activity.connect(self._agent_activity.update_task)
        self._engine.acp_result.connect(self._history.agent_result)
        self._engine.summary_progress.connect(self._on_summary_progress)
        self._engine.speaker_audio_level.connect(self._summary_indicator.voice_audio)
        self._engine.text_followup.connect(self._history.assistant_followup)
        self._chat.speaker_clicked.connect(self._ask_voice_name)

        self._engine.session_timed_out.connect(self._on_session_timed_out)
        self._end_notice = ""  # why the session is ending, re-shown once it has
        self.settings_saved.connect(self._refresh_text_availability)
        self._refresh_text_availability()

        self._dictation = ComposerDictation(self)
        self.assistant_mode = AssistantMode(self)
        self.setCentralWidget(self.assistant_mode)
        inbox.restore(self._engine.notifications)

    def toggle_session(self) -> None:
        """Toggle the voice session on/off (used by global hotkey)."""
        if self._engine.state in (EngineState.ACTIVE, EngineState.CONNECTING):
            self._on_stop()
        else:
            self._on_start()

    def _saved_rooms(self) -> dict[str, str]:
        return {c.id: c.title for c in self._history.store.list() if c.persistent}

    def _silent_event_reason(self) -> str:
        if reason := silent_reason(self._engine):
            return reason
        if QApplication.activeModalWidget() or self._stt.busy or self._start_pending:
            return "Assistant busy"
        if self._engine.state in (EngineState.CONNECTING, EngineState.STOPPING):
            return "Session changing"
        if self._engine.state == EngineState.ACTIVE:
            return "Text response in progress" if self._engine.is_text else ""
        if self._controls.has_draft():
            return "Draft in progress"
        return ""

    def _event_task(self, rule: SourceRule, event: TaskEvent) -> tuple[str, str]:
        if reason := busy_reason():
            raise RuntimeError(reason)
        quiet = self._silent_event_reason() if rule.audio else ""
        live = self._engine.state == EngineState.ACTIVE and not self._engine.is_text
        if rule.audio == LIVE_ROOM and not quiet and not live:
            thread = desktop_profiles.new_thread()
            thread.entries = [{"kind": "report", "text": event.label}]
            thread.rename(event.title if event.device_labels is not None else event.label)
            self._history.store.save(thread)
            self._history.open_for_event(thread)
            opening = (
                "This event opened a new voice conversation. Speak first in the user's "
                "language, briefly address their saved request, then listen.\n"
                + rule.instruction
                + "\n"
                + event.prompt()
            )
            self._on_start(event_opening=opening)
            return thread.id, "Audio · Start Live"
        if self._history.current and self._history.current.id == rule.room:
            self._history.save()
        task = self._engine.conversation_tasks.start_event(
            self._history.store, rule.room or None, rule.instruction, event
        )
        if rule.audio and not quiet:
            self._announcements[task.id] = (rule, self._engine.session_generation, live)
            return (
                task.room,
                "Written task · Notify in Live" if live else "Audio · Announce result",
            )
        return task.room, f"{quiet} · Written task" if quiet else ""

    def _announce_result(self, task: ConversationTask) -> None:
        if task.status == "running" or not task.trigger:
            return
        pending = self._announcements.pop(task.id, None)
        if not pending or task.status != "completed":
            return
        rule, generation, was_live = pending
        if (
            generation != self._engine.session_generation
            or not self.event_sources.active(rule)
            or busy_reason()
            or self._silent_event_reason()
            or not load_setting("conversation_memory")
        ):
            return
        if was_live:
            if self._engine.state == EngineState.ACTIVE and not self._engine.is_text:
                self._engine.announce_event(
                    "Briefly let the user know an automation finished and its result is in "
                    "Activity. Do not interrupt or change the topic."
                )
            return
        if self._history.busy:
            return
        thread = self._history.store.get(task.room)
        if thread is not None:
            self._history.open_for_event(thread)
            self._on_start(event_opening=result_opening(task.output))

    def _new_task(self) -> None:
        self._history.save()
        current = self._history.current
        try:
            rooms = self._saved_rooms() if load_setting("conversation_memory") else {}
        except sqlite3.Error:
            self._agent_activity.open_form({}, "")
            self._agent_activity.form.error.setText("Saved conversations are unavailable.")
            return
        self._agent_activity.open_form(rooms, current.id if current else "")

    def _run_task(self) -> None:
        form = self._agent_activity.form
        if reason := busy_reason():
            form.error.setText(reason)
            return
        self._history.save()
        try:
            task_id = self._engine.conversation_tasks.start(
                self._history.store,
                form.room.currentData(),
                form.instruction.toPlainText(),
                files=form.files.isChecked(),
            )
        except ValueError as exc:
            form.error.setText(str(exc))
            return
        except sqlite3.Error:
            form.error.setText("Saved conversations are unavailable.")
            return
        self._agent_activity.close_form(task_id)

    def _search_digest(self, event: Notification) -> None:
        self.event_sources.observed.emit(event)
        self._alerts.deliver(self.skill_tasks.store, event)

    def _follow_up_matched(self, item: FollowUp) -> None:
        event = Notification.matched(item)
        self.event_sources.observed.emit(event)
        if isinstance(self.follow_ups.store, SQLiteFollowUpStore):
            self._alerts.deliver(self.follow_ups.store, event)

    def _draft_event(self, event: Observation) -> None:
        """The user reviews and sends the draft. Never send or start Live here."""
        hint = self._agent_activity.inbox.message
        if self._history.busy:
            hint.setText("Finish the current session before drafting a question.")
            return
        if self._controls.has_draft():
            hint.setText("Finish your current draft first. It has been kept.")
            return
        history = self._history
        if event.room and (history.current is None or history.current.id != event.room):
            if self._finish_text_session(lambda: self._draft_event(event)):
                return
            history.select(event.room)
            if history.current is None or history.current.id != event.room:
                hint.setText("The saved conversation is unavailable.")
                return
        label = json.dumps(event.detail, ensure_ascii=False)
        if event.channel == DEVICE:
            text = "A new device appeared on my network. Can you help me set it up?"
        elif event.channel == "skill_task":
            when = f" from {event.stamp}" if isinstance(event, Notification) else ""
            text = f"Can you show me the results{when} for scheduled search {event.watch_id}?"
        elif event.channel == "follow_up":
            title = json.dumps(event.title, ensure_ascii=False)
            text = f"Can you help me check this result for {title} ({label})?"
        elif event.channel in (DOWNLOAD, FOLDER):
            text = f"Can you help me organize the file named {label}?"
        else:
            text = f"Can you help me with my reminder {label}?"
        self._agent_activity.dismiss(immediate=True)
        self._controls.draft_question(text)

    def review_whatsapp_requests(self) -> None:
        # A notification can arrive with unsaved edits in the existing dialog.
        modal = QApplication.activeModalWidget()
        if isinstance(modal, SettingsPanel):
            modal.raise_()
            modal.activateWindow()
            modal.review_whatsapp_requests()
        elif (
            modal is None
            and not self._start_pending
            and self._engine.state in (EngineState.IDLE, EngineState.ERROR, EngineState.READY)
        ):
            # Respect the same busy state as the Settings button.
            self._open_settings(guests=True)

    def _open_settings(self, *, guests: bool = False) -> None:
        if self._stt.busy:
            return
        if self._finish_text_session(lambda: self._open_settings(guests=guests)):
            return
        dlg = SettingsPanel(self)
        self.settings_opened.emit()
        if guests:
            QTimer.singleShot(0, dlg, dlg.review_whatsapp_requests)
        done = dlg.exec() == QDialog.DialogCode.Accepted
        # Built fresh on every open: without this each closed dialog stays
        # alive under the window, its pages, players and models included.
        dlg.deleteLater()
        # Done exits navigation. Escape and the window close button keep the history search.
        return_to_chat = done and not self._history.drawer.isHidden()
        if return_to_chat:
            self._history.drawer.dismiss(immediate=True)
        settings = load_settings()
        self._call_relay.apply(settings)
        if self._engine.state in (EngineState.IDLE, EngineState.ERROR):
            release_unused(settings)
        self.settings_saved.emit()
        if return_to_chat:
            self._controls.focus_input()

    def _finish_text_session(self, then: Callable[[], None]) -> bool:
        """Close a waiting text session before changing its thread or settings."""
        if self._engine.state != EngineState.READY:
            return False
        self._start_pending = True
        self._history.drawer.set_busy(True)
        task = asyncio.ensure_future(self._engine.stop())
        self._request_task = task

        def finished(done: asyncio.Future) -> None:
            self._start_finished(done)
            if not self._closed and not done.cancelled() and done.exception() is None:
                then()

        task.add_done_callback(finished)
        return True

    def set_audio_starting(self, waiting: bool) -> None:
        self.audio_starting = waiting
        self._dictation.refresh()

    def _on_start(self, capture_since: Any = None, *, event_opening: str = "") -> None:
        if self.audio_starting:
            self._chat.add_info("Waiting for system audio. You can still use Chat.")
            return
        if (
            self._stt.busy
            or self._start_pending
            or self._engine.state
            not in (
                EngineState.IDLE,
                EngineState.ERROR,
                EngineState.READY,
            )
        ):
            return  # the engine refuses it: keep the chat of the session ending
        if self._environment_changing():
            return
        settings = load_settings()
        self._history.save()
        try:
            conversation_id, context = self._history.prepare(settings)
        except ValueError as exc:
            self._chat.add_error(str(exc))
            return
        if event_opening:
            # The first instruction carries only this event or its completed result.
            context = "This is a personal voice session opened by an automation."
        self._tool_activity.clear()
        try:
            self._start_pending = True
            self._dictation.refresh()
            task = asyncio.ensure_future(
                self._engine.start(
                    settings,
                    capture_since,
                    conversation_id=conversation_id,
                    resume_context=context,
                    event_opening=event_opening,
                )
            )
            task.add_done_callback(self._start_finished)
            self._request_task = task
        except Exception as e:
            self._start_pending = False
            logger.exception("Failed to schedule engine start")
            self._chat.add_error(str(e))

    def _environment_changing(self) -> bool:
        """An install or an update is replacing the code a new session would
        run: none starts until it is done, and the chat says why."""
        reason = busy_reason()
        if reason:
            self._chat.add_info(reason)
        return bool(reason)

    def _refresh_text_availability(self) -> None:
        self._check_composer(load_settings())

    def _check_composer(self, settings: dict, *, with_draft: bool = True) -> bool:
        try:
            scoped = self._history.text_settings(settings)
        except ValueError as exc:
            reason = image_reason = str(exc)
            hint = ""
        else:
            reason = text_chat_unavailable(scoped)
            image_reason = reason or image_chat_unavailable(scoped)
            hint = (
                "Settings → Agent profiles → Text replies"
                if scoped.get("_text_agent_id")
                else CONFIGURATION_HINT
            )
        self._controls.set_text_availability(reason, hint=hint)
        self._controls.set_image_availability(image_reason)
        return not reason and not (with_draft and self._controls.images and image_reason)

    def _answer_view(self, message: dict, summary: str) -> None:
        if self._engine.is_text and (
            self._start_pending
            or self._stt.busy
            or not self._check_composer(load_settings(), with_draft=False)
        ):
            self._interactive.retry()
            self._chat.add_info("Wait for the chat to be ready, then submit again.")
            return
        task = self._engine.create_session_task(
            self._engine.answer_view(message, summary), name="view_reply"
        )

        def sent(_: asyncio.Future) -> None:
            # Voice awaits the turn in answer_view. Text hands it off to _on_send.
            if self._engine.is_text and self._request_task is not None:
                self._request_task.add_done_callback(
                    lambda _: self._interactive.finish_action(message)
                )
            else:
                self._interactive.finish_action(message)

        task.add_done_callback(sent)

    def _on_send(self, text: str, *, view_summary: str | None = None) -> None:
        text = text.strip()
        from_view = view_summary is not None
        images = () if from_view else self._controls.images
        if (
            (not text and not images)
            or self._stt.busy
            or self._start_pending
            or self._engine.state not in (EngineState.IDLE, EngineState.ERROR, EngineState.READY)
        ):
            return
        if self._engine.state != EngineState.READY and self._environment_changing():
            return  # the draft stays
        settings = load_settings()
        if not self._check_composer(settings, with_draft=not from_view):
            return
        # Title generation uses this same LLM even if Live uses a realtime provider.
        settings["conversation_mode"] = "voice_channel"
        self._history.save()
        try:
            conversation_id, context = self._history.prepare(settings, typed=True)
        except ValueError as exc:
            self._chat.add_error(str(exc))
            return
        try:
            self._start_pending = True
            self._dictation.refresh()
            task = asyncio.ensure_future(
                self._engine.start(
                    settings,
                    conversation_id=conversation_id,
                    resume_context=context,
                    text=text,
                    images=images,
                    resume_image_entries=self._history.current.entries
                    if self._history.current
                    else [],
                )
            )
            self._request_task = task
            task.add_done_callback(self._start_finished)
        except Exception as exc:
            self._start_pending = False
            logger.exception("Failed to schedule text response")
            self._chat.add_error(str(exc))
            return
        if images:
            self._chat.add_image_message(text, images)
        else:
            self._chat.add_transcription(view_summary or text, "user", True)
        self._history.changed()
        if not from_view:
            self._controls.clear_draft()
        self._controls.set_state(EngineState.CONNECTING, text_mode=True)
        self._controls.focus_input()
        self._history.drawer.set_busy(True)
        self._chat.set_text_pending(True)

    def _on_images_shared(self, images: tuple) -> None:
        """Images shared while Live: the user's entry in the chat, and a turn
        of theirs in the session, answered aloud."""
        if self._engine.state != EngineState.ACTIVE or self._engine.is_text:
            return
        self._chat.add_image_message("", images)
        self._history.changed()
        self._engine.share_images(images)

    def _start_finished(self, task: asyncio.Future) -> None:
        self._request_task = None
        self._start_pending = False
        self._engine.wake_word_start_ended()
        self._dictation.refresh()
        idle = self._engine.state in (EngineState.IDLE, EngineState.ERROR, EngineState.READY)
        self._history.drawer.set_busy(not idle)
        if idle:
            self._controls.set_state(self._engine.state, text_mode=self._engine.is_text)
            self._chat.set_text_pending(False)
            self.no_session_opened.emit()
        if not task.cancelled() and task.exception() is not None:
            logger.error("Session startup failed: %s", task.exception())

    def start_from_wake_word(self, capture_since: Any) -> None:
        """Open a session because the wake phrase was heard.

        *capture_since* marks where in the shared microphone's backlog the
        utterance began, so what was said before the session existed is
        replayed into it rather than lost to the handshake.
        """
        self._on_start(capture_since)
        if self._start_pending:
            # Other applications lowered from the phrase on (Settings → Audio),
            # until the start ends (_start_finished).
            self._engine.wake_word_heard()
        else:
            # Refused (a component installing…).  The listener stood down when
            # it heard the phrase: it must hear the next one.  A start already
            # under way says so itself when it ends without a session.
            self.no_session_opened.emit()

    def _on_stop(self) -> None:
        if self._start_pending and self._engine.state in (
            EngineState.IDLE,
            EngineState.ERROR,
            EngineState.READY,
        ):
            if self._request_task is not None:
                self._request_task.cancel()
            return
        try:
            asyncio.ensure_future(
                self._engine.cancel_response() if self._engine.is_text else self._engine.stop()
            )
        except Exception as e:
            logger.exception("Failed to schedule engine stop")
            self._chat.add_error(str(e))

    def _follow_session_for_updates(self, state: str) -> None:
        """No update runs, and none is offered, while a session is open."""
        session_open = state not in (EngineState.IDLE, EngineState.ERROR)
        update_service().set_session_open(session_open)
        self._update_notice.set_session_open(session_open)

    def _on_session_timed_out(self, reason: str) -> None:
        # Say why the session closed — a call that ends by itself with no
        # explanation reads as a crash.  Shown now, while the session winds
        # down, and again once the IDLE transition has reset the chat.
        self._chat.add_info(reason)
        self._end_notice = reason

    def _on_desktop_sharing(self, active: bool) -> None:
        self._info_bar.set_desktop_sharing(self._engine.desktop_sharing if active else None)

    def _place_voice_meter(self, inside: bool) -> None:
        # Reuse the same widget so mute, playback and the assistant home
        # keep receiving audio levels when the user switches back to chat.
        self._vu.set_compact(inside)
        if inside:
            self._interactive.footer.addWidget(self._vu, 0, Qt.AlignCenter)
        else:
            self._meter_row.addWidget(self._vu)
        self._vu.show()

    def _on_state_changed(self, state: str) -> None:
        self._history.drawer.set_busy(
            state not in (EngineState.IDLE, EngineState.ERROR, EngineState.READY)
        )
        text_mode = self._engine.is_text
        self._controls.set_in_call(
            state == EngineState.ACTIVE
            and not text_mode
            and self._engine.in_call
            and self._call_relay.running
        )
        self._interactive.set_session(state, text_mode)
        self._controls.set_state(state, text_mode=text_mode)
        welcome_visible = state in (EngineState.IDLE, EngineState.ERROR)
        self._header.setVisible(welcome_visible)
        if state == EngineState.CONNECTING:
            if not self._engine.text_session_open:
                self._session_drawer.clear_session()
                self._history.session_started()
            if text_mode:
                self._header.setVisible(not self._engine.text_session_open)
                self._chat.set_text_pending(True)
                self._conversation_stack.setCurrentWidget(self._chat)
            else:
                self._loading.start()
                self._conversation_stack.setCurrentWidget(self._loading)
        elif state == EngineState.ACTIVE:
            self._conversation_stack.setCurrentWidget(self._chat)
            self._info_bar.show()
            if not text_mode:
                self._controls.set_live_image_availability(self._engine.live_images_unavailable)
                self._vu.show()
                self._vu.start()
                self.session_active_changed.emit(True)
        elif state == EngineState.READY:
            self._conversation_stack.setCurrentWidget(self._chat)
            self._chat.finish_text_turn()
            self._history.save()
            self._history.suggest_title(ended=True)
            self._info_bar.show()
        elif state in (EngineState.IDLE, EngineState.ERROR):
            self._summary_indicator.clear()
            self._conversation_stack.setCurrentWidget(self._chat)
            has_conversation = bool(self._chat.snapshot())
            self._chat.end_session()
            self._history.save()
            self._history.suggest_title(ended=True)
            if not has_conversation:
                self._chat.reset()
            if self._end_notice and not has_conversation:
                self._chat.add_info(self._end_notice)
            self._end_notice = ""
            self._vu.stop()
            self._vu.hide()
            self._info_bar.hide()
            was_open = not self._session_drawer.isHidden()
            self._session_drawer.clear_session()
            if was_open:
                self._header._history.setFocus()
            self._tool_activity.clear()
            if not text_mode:
                self.session_active_changed.emit(False)
        elif state == EngineState.STOPPING:
            self._loading.stop()
            self._vu.stop()
        self._header.set_details_available(bool(self._history.saved_details()))

    def _on_summary_progress(self, room: str, task: str, phase: str) -> None:
        thread = self._history.current
        if (
            thread
            and thread.id == room
            and self._engine.state not in (EngineState.IDLE, EngineState.ERROR)
        ):
            self._summary_indicator.update_task(task, phase)

    def _on_transcription(
        self, text: str, role: str, is_final: bool, speaker_name: str = ""
    ) -> None:
        if self._engine.state not in (
            EngineState.ACTIVE,
            EngineState.CONNECTING,
            EngineState.STOPPING,
        ):
            return  # A late provider final must not alter a thread opened from history.
        if self._engine.is_text and role == "assistant":
            self._chat.add_text_reply(text, is_final)
        else:
            if role == "user" and is_final and text.strip() and not self._engine.is_text:
                self._interactive.voice_answer()
            if role == "assistant" and text:
                self._summary_indicator.voice_reply()
            self._chat.add_transcription(text, role, is_final, speaker_name)
        self._history.changed()
        if is_final:
            self._history.suggest_title()

    def _on_reply_interrupted(self, heard_ms: int) -> None:
        self._chat.interrupt_reply(heard_ms)
        self._history.changed()

    def _on_reply_talked_over(self) -> None:
        if self._engine.state != EngineState.ACTIVE:
            return
        self._chat.talk_over_reply()
        self._history.changed()

    def _ask_voice_name(self, voice: str) -> None:
        """A click on a voice's name in the chat: ask who it is, tell the engine."""
        from roomkit_assistant.speaker_manager import load_speakers

        known = [profile.name for profile in load_speakers()]
        known += [name for name in self._chat.given_names() if name not in known]
        name = ask_voice_name(self, voice, self._chat.voice_name(voice), known)
        if name is not None:
            self._engine.name_speaker(voice, name)

    def _on_session_info(self, info: dict) -> None:
        if self._engine.state in (EngineState.CONNECTING, EngineState.ACTIVE):
            self._session_drawer.set_session(info)
            self._history.note_session(info=info)

    def _show_session_details(self) -> None:
        if self._engine.state in (EngineState.ACTIVE, EngineState.READY):
            self._session_drawer.present(self._info_bar._details_button)
        elif details := self._history.saved_details():
            # A conversation whose session is over: what its last one ran.
            self._session_drawer.show_saved(details)
            self._session_drawer.present(self._header._details)

    def _on_session_cost(self, payload: dict) -> None:
        if self._engine.state in (
            EngineState.CONNECTING,
            EngineState.ACTIVE,
            EngineState.READY,
            EngineState.STOPPING,
        ):
            self._session_drawer.update_cost(payload)
            self._history.note_session(cost=dict(payload))

    def _on_attitude_changed(self, description: str) -> None:
        if self._engine.state in (EngineState.CONNECTING, EngineState.ACTIVE, EngineState.READY):
            self._session_drawer.set_attitude(description)
            self._history.note_session(attitude=description)

    def _on_mcp_status(self, message: str) -> None:
        self._chat.add_info(message)

    def _on_loading_status(self, message: str) -> None:
        logger.debug("Session startup: %s", message)
        self._loading.set_status(message)

    def _on_images_shown(self, images: tuple) -> None:
        # A camera card can retake a photo between turns of an open text session.
        if self._engine.state not in (EngineState.ACTIVE, EngineState.CONNECTING) and not (
            self._engine.state == EngineState.READY and self._engine.text_session_open
        ):
            return  # A late image must not alter a thread opened from history.
        self._chat.add_assistant_images(images)
        self._history.changed()

    def _on_error(self, msg: str) -> None:
        self._interactive.finish_voice_turn()
        self._summary_indicator.voice_reply()
        logger.error("Engine error: %s", msg)
        self._chat.add_error(msg)

    async def shutdown(self) -> None:
        """Finish what the app must not quit in the middle of.

        A window already closed to the tray gets no closeEvent, and the one a
        visible window gets only schedules the session's end.
        """
        if (
            self._start_pending
            and self._request_task is not None
            and self._engine.state != EngineState.STOPPING
        ):
            self._request_task.cancel()
        self._history.save()  # first: closing can fail, or be cut when it lasts too long
        await self._stop_services()
        try:
            await self._engine.shutdown()
        finally:
            self._history.save()  # the last words of the session that just ended
            self._history.close()

    async def _stop_services(self) -> None:
        """Stop what runs beside the session. One that fails or hangs is logged
        and left behind: the session after it must still be closed."""
        stops = {
            asyncio.create_task(stop(), name=name)
            for name, stop in (
                ("assistant mode", self.assistant_mode.shutdown),
                ("alerts", self._alerts.stop),
                ("scheduled skills", self.skill_tasks.stop),
                ("follow-ups", self.follow_ups.stop),
                ("WhatsApp", self.whatsapp_chat.stop),
                ("event sources", self.event_sources.stop),
            )
        }
        done, late = await asyncio.wait(stops, timeout=_SERVICES_TIMEOUT)
        for task in late:
            logger.warning("Quitting before %s finished closing", task.get_name())
            task.cancel()
        for task in done:
            if not task.cancelled() and (error := task.exception()) is not None:
                logger.error("Closing %s failed", task.get_name(), exc_info=error)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange and hasattr(self, "assistant_mode"):
            self.assistant_mode.window_state_changed()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if self.isFullScreen() and event.key() == Qt.Key_Escape:
            self.assistant_mode.escape()
            return
        if event.key() == Qt.Key_Escape and self._interactive.immersive:
            self._interactive.back_to_chat()
            return
        super().keyPressEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        # Closing the window leaves the app in the tray, which shows it again.
        self._closed = False
        super().showEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._closed = True
        self._stt.cancel()
        self._dictation.refresh()
        self._controls._attachments.close_camera()
        self._history.save()
        self._history.close()
        if (
            self._start_pending
            and self._request_task is not None
            and self._engine.state != EngineState.STOPPING
        ):
            self._request_task.cancel()
        if self._engine.state != EngineState.IDLE:
            # Schedule cleanup and give it time to finish before the loop exits.
            # This ensures MCP subprocesses are terminated and audio backends closed.
            task = asyncio.ensure_future(self._engine.stop())
            task.add_done_callback(lambda _: None)  # prevent "task not awaited" warning
        super().closeEvent(event)
        self.closed.emit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "_history"):
            self._history.drawer.resize_to_parent()
        if hasattr(self, "_session_drawer"):
            self._session_drawer.resize_to_parent()
        if hasattr(self, "_automations"):
            self._automations.resize_to_parent()
        if hasattr(self, "_agent_activity"):
            self._agent_activity.resize_to_parent()
