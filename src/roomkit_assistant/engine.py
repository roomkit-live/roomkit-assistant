"""Async engine wrapping roomkit — emits Qt signals for the UI.

The heavy lifting lives in sibling modules:

* :mod:`roomkit_assistant.engine_audio` — pure-function pipeline builders.
* :mod:`roomkit_assistant.engine_callbacks` — provider / transport callback mixin.
* :mod:`roomkit_assistant.engine_tools` — tool dispatch + attitude + desktop tools mixin.
* :mod:`roomkit_assistant.engine_realtime` — Gemini / OpenAI realtime startup mixin.
* :mod:`roomkit_assistant.engine_vc` — classic STT → LLM → TTS startup mixin.
* :mod:`roomkit_assistant.engine_text` — typed requests and streamed AI replies.

This file keeps only the Engine class shell: signals, state, session
dispatcher, teardown, and the roomkit-voice error-log bridge.
"""

from __future__ import annotations

import asyncio
import collections
import gc
import logging
import weakref
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal

from roomkit_assistant import desktop_context, desktop_profiles
from roomkit_assistant.account_tools import AccountTools
from roomkit_assistant.acp_model import MODEL_TOOL
from roomkit_assistant.acp_projects import acp_projects
from roomkit_assistant.agent_profiles import CONVERSATION, AgentProfile
from roomkit_assistant.app_logging import activity
from roomkit_assistant.audio_focus import SETTING_KEYS as AUDIO_FOCUS_SETTINGS
from roomkit_assistant.audio_focus import OtherApps
from roomkit_assistant.builtin_tools import BUILTIN_TOOLS
from roomkit_assistant.cards.search.results import SearchResults
from roomkit_assistant.cards.timer import tools as timer_tools
from roomkit_assistant.cards.timer.service import TimerService
from roomkit_assistant.cleanup import cleanup_stale_fds, post_cleanup_monitor, registered_fds
from roomkit_assistant.cli_tools import CliToolManager
from roomkit_assistant.cli_tools_config import enabled_cli_tools
from roomkit_assistant.conversation_tasks import ConversationTasks
from roomkit_assistant.desktop_tools import desktop_tools
from roomkit_assistant.engine_callbacks import STT_RECONNECT_NOTICE as STT_RECONNECT_NOTICE
from roomkit_assistant.engine_callbacks import CallbackMixin, VoiceErrorLogHandler
from roomkit_assistant.engine_realtime import RealtimeMixin
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.engine_text import TextMixin
from roomkit_assistant.engine_tools import ToolMixin
from roomkit_assistant.engine_vc import VoiceChannelMixin
from roomkit_assistant.engine_vc_helpers import mcp_servers_configured
from roomkit_assistant.image_generation import (
    GENERATE_IMAGE_TOOL,
    create_image_studio,
    images_requested,
)
from roomkit_assistant.images import ImageAttachment
from roomkit_assistant.interactive_views import InteractiveViews
from roomkit_assistant.mcp_config import enabled_mcp_servers
from roomkit_assistant.mcp_manager import MCPManager
from roomkit_assistant.message_backends import enabled_services
from roomkit_assistant.model_cache import ModelCache, close_model
from roomkit_assistant.native_realtime import gemini_duplex
from roomkit_assistant.providers import tools_enabled
from roomkit_assistant.session_cleanup import SessionCleanup
from roomkit_assistant.session_clients import SessionClients
from roomkit_assistant.session_kit import SessionKit
from roomkit_assistant.session_models import SessionModel
from roomkit_assistant.session_skills import load_skills, skill_summaries
from roomkit_assistant.session_standby import SessionStandby
from roomkit_assistant.session_tools import SessionTools
from roomkit_assistant.session_usage import SessionUsage
from roomkit_assistant.skill_approval import SkillApprovals
from roomkit_assistant.speaker_naming import NAME_SPEAKER_TOOL, with_speaker_note
from roomkit_assistant.task_progress import PROGRESS_TOOL, TaskProgress
from roomkit_assistant.task_steering import STEER_TOOL
from roomkit_assistant.tool_access import ToolAccess
from roomkit_assistant.tool_catalog import disabled_tools
from roomkit_assistant.tool_catalog import group_of as tool_group_of
from roomkit_assistant.tool_events import AppResources
from roomkit_assistant.toolset import ToolSet, tool_summaries
from roomkit_assistant.voice_tasks import VOICE_TASK_TOOL, VoiceTaskTool

if TYPE_CHECKING:
    from roomkit_assistant.acp_agents import ACPAgents

logger = logging.getLogger(__name__)

# The telemetry settings the app's kit is built with (engine_audio.build_telemetry).
_KIT_TELEMETRY = (
    "telemetry_provider",
    "telemetry_sensitive_data",
    "otlp_endpoint",
    "otlp_protocol",
    "otlp_service_name",
)


def kit_config(settings: dict | None) -> tuple:
    """What the app's kit is built from (``Engine._build_kit``): the
    conversation store, when memory is on, and the telemetry.  A session
    whose settings change it runs on a kit built anew."""
    from roomkit_assistant.memory import memory_active

    settings = settings or {}
    memory = bool(settings) and memory_active(settings)
    return (memory, *(settings.get(key) for key in _KIT_TELEMETRY))


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


class Engine(CallbackMixin, ToolMixin, RealtimeMixin, VoiceChannelMixin, TextMixin, QObject):
    """Manages roomkit voice sessions and text requests, bridging events to Qt."""

    state_changed = Signal(str)  # EngineState values
    view_reply = Signal(str, str)  # validated user message and its display text
    transcription = Signal(str, str, bool, str)  # text, role, is_final, speaker_name
    speaker_identified = Signal(str, float)  # speaker_name, confidence
    mic_audio_level = Signal(float)  # 0.0-1.0
    speaker_audio_level = Signal(float)  # 0.0-1.0
    user_speaking = Signal(bool)
    user_transcript_pending = Signal()
    ai_speaking = Signal(bool)
    voice_turn_finished = Signal()  # generation ended, including silent or failed replies
    # roomkit cut the assistant's voice (barge-in): ms of the reply heard, -1 unknown
    reply_interrupted = Signal(int)
    # The user started speaking over the reply of a full-duplex voice
    # (GPT-Live), which handles that alone: its entry ends, marked.
    reply_talked_over = Signal()
    text_reply_stopped = Signal()
    error_occurred = Signal(str)
    component_missing = Signal(str, str)  # feature key, what the chat says
    key_missing = Signal(str)  # what the chat says: the provider's key is not set
    tool_started = Signal(object)  # ToolCall
    tool_finished = Signal(object)  # ToolResult, matched by invocation ID
    card_requested = Signal(object)  # validated context card for the assistant home
    home_tap_finished = Signal(object, object)
    media_key_sent = Signal(str)
    images_shown = Signal(object)  # tuple[ImageAttachment, ...] the assistant drew or took
    mcp_status = Signal(str)  # MCP status message
    desktop_sharing_changed = Signal(bool)
    session_notice = Signal(str)  # non-fatal session info shown in the chat
    session_timed_out = Signal(str)  # why a session nobody used is closing
    loading_status = Signal(str)  # loading progress message
    session_info = Signal(dict)  # {provider, model, tools, failed_servers}
    session_cost = Signal(dict)  # {cost_usd: float|None, input_tokens, output_tokens}
    attitude_changed = Signal(str)  # attitude name (empty string = cleared)
    speaker_named = Signal(str, str)  # voice ("Speaker A"), what it is called now
    acp_permission = Signal(object)
    summary_progress = Signal(str, str, str)  # room, delegated task id, reply phase
    text_followup = Signal(str, str)  # room, assistant commentary on a proactive delivery
    acp_activity = Signal(object)  # ACPTask from the application's workers
    acp_result = Signal(str, str, str, str)  # room, project, status, output
    skill_approval_requested = Signal(object)  # SkillApproval: may a program run?
    workspace_approval_requested = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        # The app's roomkit kit, built for the first source or session
        # over the conversation store, closed when the app quits (shutdown).
        # Each session attaches to it (_session_kit) and takes it all off.
        self._kit: Any = None
        self._kit_lock = asyncio.Lock()
        self.conversation_tasks = ConversationTasks(self)
        self.timers = TimerService(self)
        self._failed_card: str | None = None
        self._search_results: SearchResults | None = None
        self.user_speaking.connect(self._reset_card_turn)
        self.voice_task_tool = VoiceTaskTool(self)
        self._task_progress = TaskProgress()
        self.conversation_tasks.updated.connect(self._task_progress.conversation)
        self.acp_permission.connect(self._task_progress.permission)
        self._acp: ACPAgents | None = None
        # What the kit was built from (kit_config), and the durable store it
        # runs over (None: in memory, conversation memory off).
        self._kit_config: tuple | None = None
        self._kit_store: Any = None
        # What the session attached to the kit: its channels, hooks, sources.
        self._session_kit: SessionKit | None = None
        # Other applications lowered while a Live session lasts (Settings → Audio): the
        # app's one audio focus, closed when the app quits.
        self._other_apps = OtherApps()
        self._desktop_context: desktop_context.DesktopContext | None = None
        self._channel: Any = None
        self._ai_channel: Any = None
        self._clients = SessionClients()
        self._session: Any = None
        self._transport: Any = None
        self._backend: Any = None  # LocalAudioBackend for voice channel mode
        self._stt: Any = None
        self._tts: Any = None
        # The next session's MCP servers, connected ahead while the wake word
        # is on, with these settings (keep_ready).
        self._standby = SessionStandby()
        self._standby_settings: dict | None = None
        # Questions before a program runs for a skill an MCP server serves.
        self._skill_approvals = SkillApprovals(
            lambda approval: self._safe_emit(self.skill_approval_requested, approval),
            lambda text: self._safe_emit(self.session_notice, text),
        )
        self._mic_muted = False
        # Join a call: the app's relay of the user's voice (set_call_relay), the call's apps.
        self._call_relay: Any = None
        self._call_apps: list[tuple[str, str]] = []
        self._state = EngineState.IDLE
        self._text_request: str | None = None
        self._text_images: tuple[ImageAttachment, ...] = ()
        self._resume_image_entries: list[dict] = []
        self._text_vision = False
        self._text_ready = False
        self._cancelling_text_response = False
        self._session_generation = 0
        self._room_id = f"conversation-{uuid4().hex}"
        # When this session began in its room (UTC): recall leaves out what it said since.
        self._session_since = datetime.now(UTC)
        self._resume_context = ""
        self._attitude: str = ""  # full description text (injected into prompt)
        self._attitude_name: str = ""  # short display name for the header
        # User's base system prompt (without attitude) — captured at session
        # start so mid-session attitude changes can recompute the full
        # prompt without reaching into channel internals.
        self._base_system_prompt: str = ""
        # Past sessions as the model reads them (memory.memory_recap), between
        # the base prompt and the attitude: an attitude change keeps it.
        self._memory_recap: str = ""
        # The settings the session started with; mid-session lookups read
        # this, never load_settings() and its keyring round-trip.
        self._session_settings: dict = {}
        # Diarization state
        self._diarization: Any = None
        self._primary_speaker_mode: bool = False
        self._primary_speaker_name: str = ""
        # The voices the STT tells apart (Muse); None when it does not.
        self._speakers: Any = None
        # Realtime partial transcription accumulator: Gemini/OpenAI send
        # incremental fragments, but the UI expects full accumulated text.
        self._partial_buffers: dict[str, str] = {}  # role → accumulated text
        self._model_cache = ModelCache()
        self._cleanup_monitor_task: asyncio.Task | None = None
        # FDs the loop watched before the session: the app's own sockets,
        # which the end-of-session FD cleanup must leave alone.
        self._fds_before_session: frozenset[int] = frozenset()
        # The session start in flight, which stop() cancels (see start()).
        self._start_task: asyncio.Task[None] | None = None
        # A start waiting for the typed session before it to close; a stop()
        # asked for meanwhile drops it.
        self._start_waiting = False
        # Tasks explicitly spawned by the engine.  Avoid sweeping
        # asyncio.all_tasks(): UI/settings/dictation tasks may legitimately
        # start while a voice session is active and must not be cancelled by
        # session cleanup.
        self._owned_tasks: set[asyncio.Task[Any]] = set()

        # Each call's intent by call id, from BEFORE_TOOL_USE until its
        # handler shows the call (register_tool_intents).
        self._tool_intents: dict[str, str] = {}
        # Background tasks the Voice Channel agent started and that have not
        # ended (agent_hooks): the idle hang-up waits for them.
        self._background_tasks: int = 0

        # Shared microphone, when one is available: the session subscribes to
        # it instead of taking the device, so speech captured before the
        # session existed can be replayed into it.
        self._capture_source: Any = None
        self._capture_since: Any = None
        self._event_started = False

        self._usage = SessionUsage()
        self._toolset: ToolSet | None = None
        self._services = SessionTools()
        self._disabled_tools: frozenset[str] = frozenset()
        # Why the live session cannot take an image the user shares, "" when
        # it can: its model sees (Voice Channel), its voice injects (realtime).
        self._live_images_reason = ""

        # Log handler to surface roomkit voice errors in the UI
        self._log_handler = VoiceErrorLogHandler(self)
        logging.getLogger("roomkit.voice").addHandler(self._log_handler)

        # Speaker RMS queue: audio arrives in bursts from the provider but
        # plays back at a steady 20 ms cadence.  We split incoming chunks
        # into block-sized RMS values and drain them with a timer that
        # matches the real playback rate.
        self._spk_rms_queue: collections.deque[float] = collections.deque(maxlen=200)
        self._spk_timer = QTimer(self)
        self._spk_timer.setInterval(20)  # one playback block
        self._spk_timer.timeout.connect(self._drain_speaker_level)

    async def shutdown(self) -> None:
        """End the session, whoever began to, and release the cached models:
        the app is quitting.  The caller bounds the wait."""
        while self._state != EngineState.IDLE:
            await self.stop()  # returns at once while another one runs
            await asyncio.sleep(0.02)
        await self.conversation_tasks.stop()
        self._standby_settings = None
        await self._standby.close()
        await self._cancel_cleanup_monitor()
        await self._model_cache.close()
        await self._close_kit()
        await self._other_apps.close()

    def create_session_task(
        self,
        coro: Any,
        *,
        name: str | None = None,
    ) -> asyncio.Task[Any]:
        """Create an asyncio task owned by the engine lifecycle."""
        task = asyncio.create_task(coro, name=name)
        self._owned_tasks.add(task)
        task.add_done_callback(self._owned_tasks.discard)
        return task

    async def _cancel_owned_tasks(self) -> None:
        """Cancel engine-owned background tasks without touching unrelated tasks."""
        current = asyncio.current_task()
        tasks = [task for task in self._owned_tasks if task is not current and not task.done()]
        if not tasks:
            return
        for task in tasks:
            logger.debug("cleanup: cancelling owned task: %s", task.get_name() or task)
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    @property
    def state(self) -> EngineState:
        return self._state

    @property
    def room_id(self) -> str:
        return self._room_id

    @property
    def session_generation(self) -> int:
        return self._session_generation

    @property
    def disabled_tools(self) -> frozenset[str]:
        return self._disabled_tools

    @property
    def desktop_sharing(self) -> desktop_context.Sharing | None:
        return self._desktop_context.sharing if self._desktop_context else None

    @property
    def app_resources(self) -> AppResources | None:
        """A typed thread keeps its widgets alive across READY and the next turn."""
        if self.state == EngineState.ACTIVE or (
            self.text_session_open and self.state in (EngineState.READY, EngineState.CONNECTING)
        ):
            return self._clients.mcp
        return None

    def task_updates(self, since: float) -> dict[str, dict]:
        live = self.state == EngineState.ACTIVE and not self.is_text
        return self._task_progress.display_updates(self._room_id if live else None, since)

    @property
    def is_text(self) -> bool:
        return self._text_request is not None

    @property
    def live_images_unavailable(self) -> str:
        """Why images cannot be shared in the live session, "" when they can."""
        return self._live_images_reason

    def dismiss_view(self) -> None:
        # Capture the original session before a switch to another conversation.
        if views := self._services.views:
            self.create_session_task(views.dismiss(), name="dismiss_view")

    async def answer_view(self, message: dict, summary: str) -> None:
        """Route a click through the original room, never an outstanding tool call."""
        from roomkit.models import InboundMessage, TextContent
        from roomkit_tools import InvalidInputError

        views = self._services.views
        room = self._room_id
        expected = EngineState.READY if self.is_text else EngineState.ACTIVE

        def current() -> bool:
            return (
                views is self._services.views
                and self._room_id == room
                and not self.in_call
                and not self._event_started
                and self.state == expected
                and "show_ui" not in self._disabled_tools
            )

        if views is None or not current():
            return
        try:
            text = await views.reply(message)
            if not current():
                return
            if self.is_text:
                self.view_reply.emit(text, summary)
                return
            if views.gemini_live:
                # Live has no AIChannel to consume a voice-room message. A click
                # is a new user turn in the original provider session.
                def sent() -> None:
                    if current():
                        self._safe_emit(self.transcription, summary, "user", True, "")

                accepted = await views.send_live_reply(self._channel, self._session, text, sent)
                if not accepted and current():
                    self.session_notice.emit("Could not send the form reply.")
                return
            self._safe_emit(self.transcription, summary, "user", True, "")
            result = await self._kit.process_inbound(
                InboundMessage(
                    channel_id="voice", sender_id="local-user", content=TextContent(body=text)
                ),
                room_id=room,
            )
            if current() and (result.blocked or result.error):
                self.session_notice.emit("Could not send the form reply.")
        except InvalidInputError:
            if current():
                self.session_notice.emit("That form has changed. Use the current view.")
        except Exception:
            if current():
                self.session_notice.emit("Could not send the form reply.")

    def share_images(self, images: tuple[ImageAttachment, ...]) -> None:
        """Images the user shares while Live: a turn of theirs, answered aloud."""
        self.create_session_task(self._share_images(images), name="share_images")

    async def _share_images(self, images: tuple[ImageAttachment, ...]) -> None:
        """Into the realtime provider's session, or into the Voice Channel's
        room as the user's message, which the conversation model sees."""
        channel, session = self._channel, self._session
        if not images or channel is None or session is None or self._kit is None:
            return
        if self._clients.images is not None:
            self._clients.images.last = images[-1]  # what "change it" edits next
        try:
            inject = getattr(channel, "inject_image", None)
            if inject is not None:  # a realtime voice
                for index, image in enumerate(images):
                    # One answer, once the last image is in.
                    await inject(
                        session,
                        image.bytes(),
                        image.mime_type,
                        silent=index < len(images) - 1,
                    )
                return
            from roomkit.models import InboundMessage

            from roomkit_assistant.image_messages import message_content

            await self._kit.process_inbound(
                InboundMessage(
                    channel_id="voice",
                    sender_id="local-user",
                    content=message_content("", images),
                ),
                room_id=self._room_id,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Sharing images failed: %s", exc)
            self.session_notice.emit(f"The image could not be shared: {exc}")

    @property
    def text_session_open(self) -> bool:
        return self.is_text and self._text_ready

    def _reset_card_turn(self, speaking: bool) -> None:
        if speaking:
            self._failed_card = None
            self._search_results = SearchResults() if self._state == EngineState.ACTIVE else None

    def _set_state(self, state: EngineState) -> None:
        """Assign the session state and notify the UI."""
        self._state = state
        self._reset_card_turn(True)
        if state == EngineState.STOPPING and not self._cancelling_text_response:
            self.stop_desktop_sharing()
        if state == EngineState.ACTIVE and (notice := self._other_apps.failure_notice()):
            self.session_notice.emit(notice)
        self.state_changed.emit(state)

    def wake_word_heard(self) -> None:
        """A session is starting because the phrase was heard: other applications go down
        now, as Settings → Audio asks, before the session holds them down itself, until
        :meth:`wake_word_start_ended`."""
        from roomkit_assistant.settings import load_setting

        self._other_apps.wake_word_heard({key: load_setting(key) for key in AUDIO_FOCUS_SETTINGS})

    def wake_word_start_ended(self) -> None:
        """The start the phrase began has ended. Live, the session holds the focus itself;
        failed, cancelled or refused, nothing does and the others come back. Never on a
        state change: from a ready text session the start stops it first."""
        self._other_apps.release_wake_word()

    def _audio_focus_option(self, settings: dict) -> dict:
        """``audio_focus`` for a Live session's local transport, when Settings → Audio lowers
        the other applications and this install can: never passed otherwise."""
        focus = self._other_apps.for_session(settings)
        return {} if focus is None else {"audio_focus": focus}

    def stop_desktop_sharing(self) -> None:
        """Revoke this session's access, including its next typed turns."""
        context, self._desktop_context = self._desktop_context, None
        if context is not None:
            context.close()
            self.desktop_sharing_changed.emit(False)

    def set_mic_muted(self, muted: bool) -> None:
        self._mic_muted = muted
        self._apply_mic_mute(self._session)

    def name_speaker(self, voice: str, name: str) -> None:
        """Put *name* on one of the voices the STT tells apart ("Speaker B");
        an empty name gives it back its label.  No-op outside such a session."""
        from roomkit_assistant.speaker_naming import name_voice

        name_voice(self, voice, name)

    def _apply_mic_mute(self, session: Any) -> None:
        """Hold *session*'s microphone to the user's mute.

        Both modes capture through a LocalAudioBackend — the realtime
        transport or the voice channel's backend — and it drops a muted
        session's frames before anything reads them.  A mute pressed while
        connecting has no session to reach yet: each start path applies it
        again as soon as its session exists.
        """
        backend = self._transport or self._backend
        if backend is None or session is None:
            return
        try:
            backend.set_input_muted(session, self._mic_muted)
        except Exception:
            logger.debug("set_input_muted failed", exc_info=True)

    # -- lifecycle dispatcher ------------------------------------------------

    def set_capture_source(self, source: Any) -> None:
        """Use a shared microphone rather than opening the device per session.

        Its lifecycle stays with the caller — the engine only subscribes.
        """
        self._capture_source = source

    def keep_ready(self, settings: dict | None) -> None:
        """Prepare each session to come ahead, as *settings* say; None stops.

        What can be done before a session is (``session_standby``) then no
        longer delays it.  Not while one runs: its end prepares the next.
        """
        self._standby_settings = settings
        if settings is None:
            self._standby.discard()
        elif self._state in (EngineState.IDLE, EngineState.ERROR):
            self._standby.prepare(settings)

    def set_call_relay(self, relay: Any) -> None:
        """The ``call_mode.CallRelay`` carrying the user's voice into the call between
        sessions. Its lifecycle stays with the caller: while it runs, a call session leaves
        the user's voice to it."""
        self._call_relay = relay

    @property
    def _call_relayed(self) -> bool:
        return self._call_relay is not None and self._call_relay.running

    @property
    def in_call(self) -> bool:
        """Whether this session joined a call (Join a call)."""
        return bool(self._call_apps)

    def _find_call(self, settings: dict) -> bool:
        """Whether this session joins a call (``call_mode.find_call``). The relay is opened
        for it first: the session leaves the user's voice to it once it runs."""
        from roomkit_assistant.call_mode import find_call

        self._call_apps = find_call(settings)
        if self._call_apps:
            self.stop_desktop_sharing()
        if self._call_apps and self._call_relay is not None:
            self._call_relay.poll()
        return self.in_call

    async def start(
        self,
        settings: dict,
        capture_since: Any = None,
        *,
        conversation_id: str | None = None,
        event_opening: str = "",
        resume_context: str = "",
        text: str | None = None,
        images: tuple[ImageAttachment, ...] = (),
        resume_image_entries: list[dict] | None = None,
    ) -> None:
        """Open a session.

        Args:
            settings: The configuration snapshot for this session.
            capture_since: Replay mark from the shared source. Set when the
                session was opened by a wake word, so the words already
                spoken reach the provider instead of being lost to the
                handshake.
            conversation_id: Room for this thread; omitted for a fresh one.
            event_opening: First spoken turn requested by an automation.
            resume_context: Fenced transcript of earlier turns in this thread.
            text: A typed message; opens an AI channel without starting audio.
            images: Attachments for the typed message; text may be empty.
            resume_image_entries: Saved messages supplying recent visual context.
        """
        if self._state not in (EngineState.IDLE, EngineState.ERROR, EngineState.READY):
            return
        if text is not None and not text.strip() and not images:
            return
        if profile := desktop_profiles.selected(settings):
            settings = desktop_profiles.session_settings(settings, profile, typed=text is not None)
        reuse = (
            self._state == EngineState.READY
            and text is not None
            and conversation_id == self._room_id
            and settings == self._session_settings
        )
        if self._state == EngineState.READY and not reuse:
            self._start_waiting = True
            await self.stop()
            if not self._start_waiting:
                return  # stopped again meanwhile: the window was closed
            self._start_waiting = False
        if event_opening:
            # An automation always opens a personal session, without microphone replay.
            settings = {**settings, "join_call": False}
            capture_since = None
        self._event_started = bool(event_opening)
        self._text_request = text
        self._text_images = images
        self._session_generation += 1
        if self._cleanup_monitor_task is not None:
            self._cleanup_monitor_task.cancel()  # A new session is no longer idle.
        self._room_id = conversation_id or f"conversation-{uuid4().hex}"
        if not reuse:
            self._desktop_context = desktop_context.DesktopContext.for_session(
                settings,
                realtime=text is None and settings.get("conversation_mode") != "voice_channel",
            )
            self._session_since = datetime.now(UTC)
            self._resume_context = resume_context
            self._resume_image_entries = list(resume_image_entries or [])
        # Claimed before any await: from here a second start() is refused.
        self._set_state(EngineState.CONNECTING)
        self._session_settings = dict(settings)
        self._disabled_tools = disabled_tools(settings)
        if not reuse:
            activity.info("Connecting %s session", "text" if text is not None else "voice")
            self._fds_before_session = registered_fds()
        self._capture_since = capture_since
        self._mic_muted = False
        # Re-attach the log handler (removed during cleanup)
        voice_logger = logging.getLogger("roomkit.voice")
        if self._log_handler not in voice_logger.handlers:
            self._log_handler._engine_ref = weakref.ref(self)
            voice_logger.addHandler(self._log_handler)

        if not reuse:
            self._usage = SessionUsage()

        # Its own task, so stop() can cancel it wherever it is waiting.
        task = asyncio.create_task(self._open_session(settings), name="engine_start")
        self._start_task = task
        try:
            await task
        except asyncio.CancelledError:
            if not self._caller_cancelled():
                return  # stop() cancelled the start, and tears it down
            await self.stop()
            raise
        finally:
            self._start_task = None
        if event_opening and self.state == EngineState.ACTIVE:
            self.announce_event(event_opening, opening=True)

    def announce_event(self, instruction: str, *, opening: bool = False) -> None:
        """Tie a delivery to this session's lifetime, including the wait for idle."""
        from roomkit_assistant.event_voice import deliver_voice

        self.create_session_task(
            deliver_voice(self, self._session, instruction, opening=opening),
            name="event_voice",
        )

    async def _open_session(self, settings: dict) -> None:
        if self._text_request is not None:
            if self._text_ready:
                await self._send_text_turn(self._text_request)
            else:
                await self._start_text(settings, self._text_request)
            return
        mode = settings.get("conversation_mode", "realtime")
        if mode == "voice_channel":
            await self._start_voice_channel(settings)
        else:
            await self._start_realtime(settings)

    @staticmethod
    def _caller_cancelled() -> bool:
        task = asyncio.current_task()
        return task is not None and task.cancelling() > 0

    def _accumulate_usage(self, usage: dict, *, task: bool = False) -> None:
        self._usage.add(usage, task=task)
        self._safe_emit(self.session_cost, self._usage.snapshot())

    def _add_image_cost(self, usage: dict, pricing: Any) -> None:
        if self._usage.add_image(usage, pricing):
            self._safe_emit(self.session_cost, self._usage.snapshot())

    def _tool_group(self, name: str) -> str:
        """Where a tool comes from, as the session panel groups it: the app's
        own by their group in Tools & Skills → Built-in tools, then CLI tools, then the
        MCP server that serves it."""
        if group := tool_group_of(name):
            return group
        if self._clients.cli is not None and self._clients.cli.has_tool(name):
            return "CLI tools"
        if self._toolset is not None:
            return self._toolset.servers.get(name) or "Other tools"
        if self._clients.mcp is not None and (server := self._clients.mcp.get_tool_server(name)):
            return str(server)
        return "Other tools"

    def _emit_session_info(
        self,
        *,
        provider: str,
        model: str,
        tools: list[dict],
        skills_registry: Any,
        mode: str,
        models: list[SessionModel],
        agent: list[dict] | None = None,
    ) -> None:
        """Tell the UI's session panel what this session runs: models by role,
        tools, skills, the agent's turn-taking, the MCP servers that failed —
        and the attitude."""
        skill_info = skill_summaries(skills_registry, self._clients.mcp)
        if self._clients.images is not None:
            models = [
                *models,
                {
                    "role": "Images",
                    "provider": self._clients.images.provider_name,
                    "model": self._clients.images.model,
                    "description": "Draws when asked (generate_image).",
                },
            ]
        info: dict = {
            "provider": provider,
            "model": model,
            "mode": mode,
            "models": models,
            "tools": [
                {**summary, "group": self._tool_group(summary["name"])}
                for summary in tool_summaries(tools)
            ],
            "skills": skill_info,
        }
        if self._session_kit is not None and self._session_kit.acp_tools:
            # A registered ACP tool takes precedence over an MCP namesake.
            acp = tool_summaries(self._session_kit.acp_tools)
            names = {item["name"] for item in acp}
            info["tools"] = [t for t in info["tools"] if t["name"] not in names]
            info["tools"].extend({**t, "group": "ACP agents"} for t in acp)
        if agent:
            info["agent"] = list(agent)
        if self._clients.mcp and self._clients.mcp.failed_servers:
            info["failed_servers"] = list(self._clients.mcp.failed_servers)
        activity.info(
            "Session ready (%s) · %s / %s · tools %d · skills %d",
            mode,
            provider,
            model,
            len(info["tools"]),
            len(skill_info),
        )
        self.session_info.emit(info)
        if self._attitude_name:
            self.attitude_changed.emit(self._attitude_name)

    def _build_kit(self, kit_cls: type, settings: dict | None) -> tuple[Any, Any]:
        """A RoomKit with the settings' telemetry and, when memory is on, its store.

        Returns ``(kit, store)``; ``store`` is None without persistent memory
        (roomkit then keeps its own in-memory store).
        """
        from roomkit_assistant.engine_audio import build_telemetry
        from roomkit_assistant.memory import build_store

        telemetry = build_telemetry(settings) if settings else None
        store = build_store(settings) if settings else None
        kit = kit_cls(telemetry=telemetry, store=store) if store else kit_cls(telemetry=telemetry)
        return kit, store

    async def _attach_session(
        self, kit_cls: type, settings: dict | None
    ) -> tuple[SessionKit, Any]:
        """The session's hold on the app's kit (``session_kit``), and the
        durable store the kit runs over (None: in memory).

        *kit_cls* builds the kit when the app has none yet.  The hold lasts
        until the session's teardown: a realtime retry keeps it.
        """
        if self._session_kit is None:
            kit = await self._app_kit(kit_cls, settings)
            session = self._session_kit = SessionKit(kit)
            projects = acp_projects(settings)
            if self._acp is None and projects:
                from roomkit_assistant.acp_agents import ACPAgents

                self._acp = ACPAgents(
                    kit,
                    self.acp_permission.emit,
                    self.acp_result.emit,
                    self.acp_activity.emit,
                    partial(self._safe_emit, self.summary_progress),
                )
            if self._acp is not None and (
                projects
                or (settings or {}).get(desktop_profiles.SETTING, CONVERSATION) == CONVERSATION
            ):
                session.acp = self._acp
                session.projects = await self._acp.configure(projects, self.session_notice.emit)
            if self._call_apps:
                from roomkit_assistant.call_mode import register_call_routes

                register_call_routes(session, self)
        return self._session_kit, self._kit_store

    async def event_kit(self) -> Any:
        """Share the conversation kit with app sources, even before the first turn."""
        from roomkit import RoomKit

        from roomkit_assistant.settings import load_setting

        async with self._kit_lock:
            # Only a session may select a new kit during setup or teardown.
            if self.state not in (EngineState.IDLE, EngineState.ERROR):
                return self._kit
            settings = {key: load_setting(key) for key in ("conversation_memory", *_KIT_TELEMETRY)}
            return await self._ensure_kit(RoomKit, settings)

    async def _app_kit(self, kit_cls: type, settings: dict | None) -> Any:
        async with self._kit_lock:
            return await self._ensure_kit(kit_cls, settings)

    async def _ensure_kit(self, kit_cls: type, settings: dict | None) -> Any:
        """The app's kit: built for the first source or session, and again when a
        session's settings change what it is built from (conversation memory,
        telemetry, ``kit_config``) — no session holds the old one then.

        The kit's own framework event handlers are registered here, once:
        roomkit cannot remove a ``kit.on`` handler, so no session adds one.
        """
        from roomkit_assistant.hooks import register_voice_events
        from roomkit_assistant.session_ending import register_session_end

        config = kit_config(settings)
        if self._kit is not None and config == self._kit_config:
            return self._kit
        if self._acp is not None and self._acp.running:
            self.loading_status.emit(
                "Waiting for coding agents before changing storage or telemetry…"
            )
            await self._acp.idle.wait()
        await self._close_kit()
        watched = registered_fds()
        kit, store = self._build_kit(kit_cls, settings)
        # The kit outlives this session: what it watches is not the session's
        # for the end-of-session FD pass to remove.
        self._fds_before_session |= registered_fds() - watched
        self._kit, self._kit_config, self._kit_store = kit, config, store
        register_voice_events(kit, self)
        register_session_end(kit, self)
        self._task_progress.register(kit)
        return kit

    async def cancel_project_tasks(self, room: str) -> None:
        if self._acp is not None:
            for task in self._acp.tasks_in(room):
                await self._kit.cancel_task(task)
            self._acp.finished_models.pop(room, None)
        self._task_progress.forget(room)

    async def _close_kit(self) -> None:
        """Close the app's kit: when the app quits, or before one built from
        other settings.  No session is attached to it then."""
        if self._kit is not None:
            await self.conversation_tasks.stop(kit=self._kit)
        kit, self._kit = self._kit, None
        self._acp = None
        self._kit_config = self._kit_store = None
        if kit is None:
            return
        try:
            logger.debug("Closing roomkit …")
            await kit.close()
            logger.debug("roomkit closed")
        except Exception:
            logger.exception("kit.close() failed")
        finally:
            self._task_progress.forget()

    def _enter_active(self) -> None:
        """Hand the session to the UI — unless stop() took the start over.

        stop() cancels the start task, so the start never gets here; this
        holds if some awaited step swallowed that cancellation.
        """
        if self._state != EngineState.CONNECTING:
            raise asyncio.CancelledError("the session start was stopped")
        self._set_state(EngineState.ACTIVE)
        if self._desktop_context is not None and not self.in_call:
            self._desktop_context.start(self)

    async def _fail_start(
        self, message: str, *, missing: str = "", key_missing: bool = False
    ) -> None:
        """Tear a failed start down, then report it.

        STOPPING holds through the teardown: nothing — Start, Reset, the wake
        word — can open another session, or run a second teardown, while this
        one's resources are still being released.  ERROR only once they are.
        A start that needed a backend this install lacks (*missing*, a
        feature key) is reported as such: what is missing, not an error.
        So is one whose provider has no key yet (*key_missing*).
        """
        self._set_state(EngineState.STOPPING)
        try:
            await self._cleanup()
        except Exception:
            logger.exception("Error during the cleanup of a failed start")
        finally:
            self._set_state(EngineState.ERROR)
        if missing:
            self.component_missing.emit(missing, message)
        elif key_missing:
            self.key_missing.emit(message)
        else:
            self.error_occurred.emit(message)

    async def _cancel_start(self) -> None:
        """Cancel a session start still in flight; return once it has unwound."""
        task = self._start_task
        if task is None or task.done() or task is asyncio.current_task():
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    def _conversation_turn_config(self, toolset: ToolSet) -> Any:
        """Tools and any speaker and desktop notes for a text or Voice Channel turn."""
        provide = toolset.turn_config()
        if self._speakers is not None:
            provide = with_speaker_note(provide, self)
        if self._desktop_context is not None:
            provide = self._desktop_context.turn_config(provide, self)
        return provide

    async def _load_conversation_tools(
        self, settings: dict, llm_provider_name: str
    ) -> tuple[ToolSet, Any]:
        """The session's tools and skills: none for a local model with
        "supports tool use" off.  Returns ``(toolset, skills_registry)``."""
        if not tools_enabled(settings, llm_provider_name):
            logger.info("Local model tool support disabled — skipping MCP/tools")
            return ToolSet(builtin=[], cli=[], mcp=[]), None
        if mcp_servers_configured(settings):
            self.loading_status.emit("Connecting MCP servers…")
        session_builtins = []
        if self._speakers is not None and "name_speaker" not in disabled_tools(settings):
            # The assistant names the voices it hears introduced, unless the
            # user turned the tool off (Tools & Skills → Built-in tools).
            session_builtins.append(NAME_SPEAKER_TOOL)
            self._speakers.assistant_names = True
        toolset = await self._setup_tools(settings, session_builtins=session_builtins)
        return toolset, await self._load_all_skills(settings, toolset)

    async def _load_all_skills(self, settings: dict, toolset: ToolSet) -> Any:
        return await load_skills(
            settings,
            toolset,
            self._clients.mcp,
            self._skill_approvals,
            loading=self.loading_status.emit,
            notice=self.session_notice.emit,
            mcp_notice=self.mcp_status.emit,
        )

    async def _setup_tools(
        self, settings: dict, *, session_builtins: list[dict] | None = None
    ) -> ToolSet:
        """Connect MCP servers, probe CLI tools, and group both with the built-ins.

        *session_builtins* are built-ins only this session serves (the
        engine handles them), declared before MCP tools claim their names.
        What the servers published on using their tools comes with them.
        The app tools the user turned off (Tools & Skills → Built-in tools) are left out:
        none is built, and the engine refuses a call to one.
        """
        cli_tools = await self._setup_cli_tools(settings)
        mcp_tools = await self._setup_mcp_tools(settings)
        off = disabled_tools(settings)
        self._disabled_tools = off
        if self._services.accounts:
            self._services.accounts.close()
        services = self._services = SessionTools()

        def display(card: Any) -> None:
            if self._services is services and self._cards_allowed():
                self._safe_emit(self.card_requested, card)

        builtin = [
            tool
            for tool in BUILTIN_TOOLS
            if tool["name"] not in timer_tools.ACTIONS or timer_tools.enabled(tool["name"], off)
        ]
        builtin += desktop_tools() + list(session_builtins or [])
        if self.in_call:
            builtin = [tool for tool in builtin if tool["name"] != "show_card"]
        if self._desktop_context is not None and self._desktop_context.realtime:
            builtin.append(dict(desktop_context.TOOL))
        if acp_projects(settings) or (self._acp and self._acp.models_in(self._room_id)):
            builtin.append(MODEL_TOOL)
        if self._progress_available(settings):
            builtin.extend((PROGRESS_TOOL, STEER_TOOL))
        if self.voice_task_tool.available(settings):
            builtin.append(VOICE_TASK_TOOL)
        # Declared only when a persistent store will actually answer it — a
        # dead tool in the declaration teaches the model to call into a void.
        from roomkit_assistant.memory import RECALL_TOOL, memory_active

        if memory_active(settings):
            builtin.append(dict(RECALL_TOOL))
        if "generate_image" not in off and self._open_image_studio(settings):
            builtin.append(dict(GENERATE_IMAGE_TOOL))
        if self.follow_ups is not None and not self.in_call and not self._event_started:
            from roomkit_assistant.follow_ups.tools import definition as watch_definition

            if watch := watch_definition(settings, off):
                builtin.append(watch)
        if self.skill_tasks is not None and not self.in_call and not self._event_started:
            from roomkit_assistant.skill_tasks.tools import definition as task_definition

            if task := task_definition(settings, off):
                builtin.append(task)
        if self.notifications is not None and not self.in_call and not self._event_started:
            from roomkit_assistant.notification_tool import TOOL as NOTIFICATIONS_TOOL

            if any(t["name"] in {"manage_watches", "manage_automations"} for t in builtin):
                builtin.append(dict(NOTIFICATIONS_TOOL))
        # Gemini Duplex cannot accept a text turn for the user's button click.
        gemini_live = (
            not self.is_text
            and settings.get("conversation_mode", "realtime") == "realtime"
            and settings.get("provider", "gemini") == "gemini"
            and not gemini_duplex(settings)
        )
        if (
            self.present_view is not None
            and "show_ui" not in off
            and not self.in_call
            and not settings.get("join_call")
            and not self._event_started
            and (
                self.is_text or settings.get("conversation_mode") == "voice_channel" or gemini_live
            )
        ):
            services.views = InteractiveViews.create(gemini_live=gemini_live)
            if services.views is not None:
                builtin.extend(services.views.definitions())
        self._setup_checklist(builtin, off)
        self._setup_recipe(builtin, off)
        self._setup_clocks(builtin, off)
        self._setup_agenda(settings, builtin, off)
        self._setup_home(settings, builtin, off)
        if not self.in_call:
            services.accounts = AccountTools(self.workspace_approval_requested.emit)
            builtin += services.accounts.install(settings, self.session_notice.emit)
            builtin += services.install_lookups(settings, off, display, self.session_notice.emit)
            builtin += services.install_network(settings, off, self.session_notice.emit)
        builtin += await services.install_files_and_web(
            settings,
            off,
            self.session_notice.emit,
            cards="show_card" not in off and not self.in_call and not self._event_started,
        )
        builtin += self._setup_communications(settings, off)
        self._toolset, dropped = ToolSet.resolve(
            builtin, cli_tools, mcp_tools, disabled=off, manager=self._clients.mcp
        )
        if raw := settings.get("_tool_profile"):
            profile = AgentProfile.model_validate_json(raw)
            origins = {}
            if self._clients.cli:
                origins.update({k: (v, "") for k, v in self._clients.cli.grants.items()})
            if services.accounts:
                origins.update({k: (v, k) for k, v in services.accounts.grants.items()})
            if self._clients.mcp:
                origins.update(
                    {
                        name: origin
                        for name, origin in self._clients.mcp.origins.items()
                        if name in self._toolset.servers
                    }
                )
            self._toolset = self._toolset.restrict(
                ToolAccess(profile, origins), autonomous=self._event_started
            )
        if dropped:
            self.mcp_status.emit(
                f"MCP tools not offered (name taken or invalid): {', '.join(dropped)}"
            )
        return self._toolset

    def _setup_communications(self, settings: dict, off: frozenset[str]) -> list[dict]:
        messages = enabled_services(settings, off)
        calls = settings.get("phone_enabled") is True
        if (calls or messages) and not self.in_call and not self._event_started:
            from roomkit_assistant.phone_tools import PhoneSetupError, PhoneTools

            try:
                self._clients.phone = PhoneTools(self, settings, off)
                return self._clients.phone.definitions()
            except PhoneSetupError as exc:
                self.session_notice.emit(str(exc))
            except (ImportError, KeyError, TypeError, ValueError):
                self.session_notice.emit(
                    "Phone unavailable. Check the configured services and their installation."
                )
        return []

    def _open_image_studio(self, settings: dict) -> bool:
        """The provider generate_image draws with, as the Images tab sets it.

        One that cannot run (not installed, no key) leaves the session without
        the tool, and the chat says why: a dead tool in the declaration
        teaches the model to call into a void.
        """
        if not images_requested(settings):
            return False
        try:
            self._clients.images = create_image_studio(settings)
        except Exception as exc:
            logger.warning("Image generation unavailable: %s", exc)
            self.session_notice.emit(f"The assistant cannot draw images: {exc}")
            return False
        logger.debug(
            "Image generation: %s (%s)",
            self._clients.images.provider_name,
            self._clients.images.model,
        )
        return True

    async def _setup_cli_tools(self, settings: dict) -> list[dict]:
        """Build tools for each declared CLI binary."""
        declared = enabled_cli_tools(settings.get("cli_tools", "[]"))
        if not declared:
            return []
        self.loading_status.emit("Reading CLI tools…")
        self._clients.cli = CliToolManager(declared)
        await self._clients.cli.probe_all()
        if self._clients.cli.failed_tools:
            # A declared tool that never reaches the model must say so — a log
            # line alone reads as "it worked" from the chat.
            failed = ", ".join(self._clients.cli.failed_tools)
            self.mcp_status.emit(f"CLI tools unavailable: {failed}")
        return self._clients.cli.get_tools()

    async def _setup_mcp_tools(self, settings: dict) -> list[dict]:
        """Connect MCP servers and return the tools they expose."""
        mcp_servers = enabled_mcp_servers(settings.get("mcp_servers", "[]"))
        if not mcp_servers:
            return []

        self._clients.mcp = await self._standby.take(mcp_servers)
        if self._clients.mcp is None:
            self._clients.mcp = MCPManager(mcp_servers)
            await self._clients.mcp.connect_all()
        self._clients.mcp.ask_workspace = self.workspace_approval_requested.emit
        discovered = self._clients.mcp.get_tools()

        if self._clients.mcp.failed_servers:
            self.mcp_status.emit(f"MCP failed: {self._clients.mcp.describe_failures()}")

        if discovered and logger.isEnabledFor(logging.DEBUG):
            names = ", ".join(t["name"] for t in discovered)
            logger.debug("MCP tools: %s", names)

        # MCP connection failures (especially aborts) leak anyio
        # CancelScope timers that spin at 0ms → 100% CPU.
        # Clean immediately + delayed pass for timers that re-create
        # themselves via call_soon.
        cleanup_stale_fds(timers_only=True)
        asyncio.get_running_loop().call_later(0.5, lambda: cleanup_stale_fds(timers_only=True))

        return discovered

    async def stop(self) -> None:
        cancelling_reply = self._cancelling_text_response
        if (
            self._state
            not in (
                EngineState.ACTIVE,
                EngineState.CONNECTING,
                EngineState.ERROR,
                EngineState.READY,
            )
            and not cancelling_reply
        ):
            self._start_waiting = False
            return
        self._cancelling_text_response = False
        # Guard re-entrancy immediately — before any await — so a second
        # call (e.g. a session that ends by itself + user click) is rejected.
        self._set_state(EngineState.STOPPING)
        reason = getattr(self._session, "end_reason", None)
        try:
            # A start still connecting is stopped where it waits, and the
            # teardown runs once it has unwound, never alongside it.
            try:
                await self._cancel_start()
            finally:
                await self._cleanup()
        except Exception:
            logger.exception("Error during stop")
        else:
            if isinstance(reason, str) and reason:
                activity.info("Session ended (%s)", reason.replace("_", " "))
            else:
                activity.info("Session ended")
        finally:
            self._attitude = ""
            self._attitude_name = ""
            self._log_handler.reset()
            self._set_state(EngineState.IDLE)

    async def _close_unowned_backends(self, cleanup: SessionCleanup) -> None:
        """Close the audio backends no channel on the kit took over.

        A stop while the session is still being built (MCP servers
        connecting, models loading) lands before its voice channel is on the
        kit — and that channel's close is what otherwise closes the backend
        and its AEC.
        """
        for backend in (self._transport, self._backend):
            if backend is None:
                continue
            with cleanup.step("unowned audio backend"):
                await backend.close()

    async def _cleanup(self) -> None:
        """Tear the session down, in the order the fixes below depend on."""
        cleanup = SessionCleanup()
        with cleanup.step("account tools"):
            if self._services.accounts:
                self._services.accounts.close()
        with cleanup.step("approvals"):
            self._skill_approvals.cancel_all()
            if self._toolset and self._toolset.access:
                self._toolset.access.close()
        with cleanup.step("speaker meter"):
            self._spk_timer.stop()
            self._spk_rms_queue.clear()
        with cleanup.step("monitor"):
            await self._cancel_cleanup_monitor()
        with cleanup.step("tasks"):
            await self._cancel_owned_tasks()
        self._background_tasks = 0
        await self._end_voice_session(cleanup)
        gc.unfreeze()
        # Close unshared TTS and STT before removing the channel. Its backend is
        # closed by SessionKit while cached providers stay open across sessions.
        for role, model in (("tts", self._tts), ("stt", self._stt)):
            if model is not None and not self._model_cache.owns(role, model):
                with cleanup.step(role):
                    await close_model(model)

        await self._clients.before_detach(cleanup)
        with cleanup.step("session"):
            await self._detach_session(cleanup)
        await self._clients.after_detach(cleanup)
        logging.getLogger("roomkit.voice").removeHandler(self._log_handler)
        if self._diarization is not None and not self._model_cache.owns(
            "diarization", self._diarization
        ):
            with cleanup.step("diarization"):
                self._diarization.close()
        self._forget_session()
        with cleanup.step("event loop"):
            await self._finalize_event_loop()
        cleanup.finish()

    async def _cancel_cleanup_monitor(self) -> None:
        """Cancel a post_cleanup_monitor still running from the last session."""
        task, self._cleanup_monitor_task = self._cleanup_monitor_task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _end_voice_session(self, cleanup: SessionCleanup) -> None:
        if self._backend and self._session:
            with cleanup.step("microphone"):
                await self._backend.stop_listening(self._session)
            with cleanup.step("voice backend"):
                await self._backend.disconnect(self._session)
        elif self._channel and self._session:
            with cleanup.step("realtime channel"):
                await self._channel.end_session(self._session)

    async def _detach_session(self, cleanup: SessionCleanup) -> None:
        """Take the session off the app's kit, which stays open
        (``session_kit``): its sources, its channels — closed, their in-flight
        turns and streams with them, and VoiceChannel.close() closes the
        backend (close_providers only gates STT/TTS) —, its background tasks
        and its hooks.  A stop before the session's voice channel was on the
        kit closes the audio backends directly."""
        session, self._session_kit = self._session_kit, None
        if session is None or not session.owns("voice"):
            await self._close_unowned_backends(cleanup)
        if session is not None:
            # Force a fresh kit on the next use if a channel or hook remains.
            previous = self._kit_config
            self._kit_config = None
            await session.detach()
            if not getattr(session, "detach_failed", False):
                self._kit_config = previous

    def _forget_session(self) -> None:
        """Drop every reference the session held.

        ``self._attitude`` is kept across reconnects; stop() clears it when
        the user explicitly ends the session.
        """
        self._channel = None
        self._clients = SessionClients()
        self._tool_intents.clear()
        self._services = SessionTools()
        self._toolset = None
        self._disabled_tools = frozenset()
        self._live_images_reason = ""
        self._text_ready = False
        self._text_images = ()
        self._resume_image_entries = []
        self._ai_channel = None
        self._session = None
        self._session_kit = None  # the kit itself stays, for the next session
        self._transport = None
        self._backend = None
        self._call_apps = []
        self._stt = None
        self._tts = None
        self._diarization = None
        self._primary_speaker_mode = False
        self._primary_speaker_name = ""
        self._speakers = None
        self._partial_buffers.clear()
        self._base_system_prompt = ""
        self._memory_recap = ""
        self._resume_context = ""
        self._event_started = False

    async def _finalize_event_loop(self) -> None:
        """Let cancelled tasks finish, then clear what MCP/anyio left behind.

        Closing the session's channels cancels VoiceChannel's scheduled tasks,
        but they need event-loop iterations to actually finalize (receive
        CancelledError).
        Yield first, so cleanup_stale_fds() does not kill the timer handles
        those tasks need — they would stay stuck "cancelling" forever and
        accumulate across sessions.  Only FDs the session registered go: the
        app's own were there before it.
        """
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        keep = self._fds_before_session
        if self._acp is not None:
            keep = keep | self._acp.fds
        cleanup_stale_fds(keep=keep)
        # The orphaned anyio timers may only appear after the current
        # event-loop iteration completes (they re-create themselves via
        # call_soon).  A delayed second pass catches them without
        # interfering with ongoing task finalization.
        generation = self._session_generation

        def finish_cleanup() -> None:
            # A typed reply can be followed immediately by another request,
            # whose timers are its own to handle.
            if self._session_generation == generation and self.state in (
                EngineState.IDLE,
                EngineState.ERROR,
            ):
                # Timers only: a socket opened since the pass above is the app's.
                cleanup_stale_fds(timers_only=True)
                self.keep_ready(self._standby_settings)

        asyncio.get_running_loop().call_later(0.1, finish_cleanup)
        self._cleanup_monitor_task = self.create_session_task(
            post_cleanup_monitor(),
            name="post_cleanup_monitor",
        )
