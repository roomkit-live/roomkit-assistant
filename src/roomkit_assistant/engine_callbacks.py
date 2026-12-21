"""Realtime provider callback mixin for the voice engine.

Every ``_on_*`` method here is wired onto a realtime provider and must
tolerate being invoked after the Qt object has been deleted — hence
``_safe_emit``, which guards every ``.emit()`` call and logs failures at
DEBUG.
"""

from __future__ import annotations

import asyncio
import collections
import weakref
from typing import TYPE_CHECKING

from roomkit_assistant.cleanup import cleanup_stale_fds

if TYPE_CHECKING:
    from roomkit_assistant.engine import Engine
    from roomkit_assistant.session_tools import SessionTools
import logging
from collections.abc import Callable
from typing import Any

from roomkit_assistant.engine_audio import friendly_error
from roomkit_assistant.engine_state import EngineState

logger = logging.getLogger(__name__)


class CallbackMixin:
    """Realtime provider event handlers for ``Engine``.

    The mixin doesn't own any state — every attribute referenced here
    (``_state``, ``_spk_rms_queue``) lives on the concrete ``Engine``
    class.  The annotations below let mypy resolve those attribute types
    inside mixin methods.
    """

    _state: EngineState
    _session: Any
    _services: SessionTools
    _session_settings: dict
    _spk_rms_queue: collections.deque[float]

    def _safe_emit(self, signal: Any, *args: Any) -> None:
        """Emit *signal*, tolerating deletion of the underlying C++ object."""
        try:
            signal.emit(*args)
        except Exception:
            logger.debug("signal emit failed (Qt object deleted?)", exc_info=True)

    def _register_callbacks(self, provider: Any, transport: Any) -> None:
        # NOTE: on_transcription is NOT registered here — the channel fires
        # ON_TRANSCRIPTION hooks which register_realtime_hooks() handles.
        # Registering both would cause double transcription in the UI.
        provider.on_speech_start(self._on_speech_start)
        provider.on_speech_end(self._on_speech_end)
        provider.on_response_start(self._on_response_start)
        provider.on_response_end(self._on_response_end)
        provider.on_error(self._on_provider_error)
        provider.on_usage(self._realtime_usage_handler())

    def _realtime_usage_handler(self) -> Callable[[Any, dict], None]:
        """A provider's ``on_usage`` callback: each report joins the session totals.

        roomkit relays the provider's reports (RFC §12.4.2): one response's
        ``input_tokens``/``output_tokens``, beside a breakdown of the
        provider's own.  They go through the voice channel's accounting, so
        the info bar shows realtime tokens too — without a cost: realtime
        catalogs carry no price (audio tokens are priced apart).

        GPT-Live bills session seconds and puts its hosted backend's tokens
        under ``backend``.  That record stays in the session's usage map
        until the turn ends, so the next report (the seconds) repeats it:
        it is counted when it changes, once.
        """
        last_backend: dict | None = None

        def on_usage(_session: Any, usage: dict) -> None:
            nonlocal last_backend
            if self._state not in (EngineState.ACTIVE, EngineState.CONNECTING):
                return
            tokens = _token_counts(usage)
            backend = usage.get("backend")
            if isinstance(backend, dict) and backend != last_backend:
                last_backend = backend
                backend_tokens = _token_counts(backend)
                tokens = {key: tokens[key] + backend_tokens[key] for key in tokens}
            if any(tokens.values()):
                self._accumulate_usage(tokens)  # type: ignore[attr-defined]

        return on_usage

    def _drain_speaker_level(self) -> None:
        """Pop one RMS value per timer tick → matches real playback cadence."""
        if self._spk_rms_queue:  # type: ignore[attr-defined]
            self.speaker_audio_level.emit(self._spk_rms_queue.popleft())  # type: ignore[attr-defined]

    def _on_speech_start(self, session: Any) -> None:
        # Fish can start streaming an answer before it transcribes the question.
        # Only the active session can reserve a place in the current thread.
        if (
            self._state == EngineState.ACTIVE
            and session is self._session
            and self._session_settings.get("provider") == "fish_audio"
        ):
            self._safe_emit(self.user_transcript_pending)  # type: ignore[attr-defined]
        self._safe_emit(self.user_speaking, True)  # type: ignore[attr-defined]

    def _on_speech_end(self, _s: Any) -> None:
        self._safe_emit(self.user_speaking, False)  # type: ignore[attr-defined]

    def _on_response_start(self, session: Any) -> None:
        if session is self._session and self._services.views is not None:
            self._services.views.live_speech(True)
        self._safe_emit(self.ai_speaking, True)  # type: ignore[attr-defined]

    def _on_response_end(self, session: Any) -> None:
        if session is self._session and self._services.views is not None:
            self._services.views.live_speech(False)
        self._safe_emit(self.ai_speaking, False)  # type: ignore[attr-defined]

    def _on_provider_error(self, session: Any, code: str, message: str) -> None:
        # Suppress errors during shutdown — WebSocket close races are expected
        if self._state not in (EngineState.ACTIVE, EngineState.CONNECTING):  # type: ignore[attr-defined]
            logger.debug("Suppressed provider error (%s): %s: %s", self._state, code, message)  # type: ignore[attr-defined]
            return
        if session is self._session and self._services.views is not None:
            self._services.views.finish_live_response()
        friendly = friendly_error(code, message)
        logger.warning("Provider error: %s: %s → %s", code, message, friendly)
        if self._state == EngineState.ACTIVE and _has_ended(session):  # type: ignore[attr-defined]
            # The connection is gone, not one reply: without this the app stayed
            # Live, microphone open, in front of nobody.  (A start that fails
            # on it tears itself down.)
            self.create_session_task(  # type: ignore[attr-defined]
                self._end_lost_session(friendly), name="engine_stop_connection_lost"
            )
            return
        self._safe_emit(self.error_occurred, friendly)  # type: ignore[attr-defined]

    async def _end_lost_session(self, message: str) -> None:
        """Close a session its provider ended, then say why: an error shown
        before could go with the chat the end of a session resets."""
        await self.stop()  # type: ignore[attr-defined]
        self._safe_emit(self.error_occurred, message)  # type: ignore[attr-defined]


def _has_ended(session: Any) -> bool:
    """Whether roomkit gave *session* up: it marks it ended, then reports why."""
    from roomkit.voice import VoiceSessionState

    return getattr(session, "state", None) == VoiceSessionState.ENDED


def _token_counts(usage: dict) -> dict[str, int]:
    """The two totals roomkit fixes, as ints; absent or garbage counts as zero."""
    from roomkit_assistant.session_usage import _usage_int

    return {key: _usage_int(usage, key) for key in ("input_tokens", "output_tokens")}


# ---------------------------------------------------------------------------
# Voice error log handler — surfaces roomkit errors in the chat
# ---------------------------------------------------------------------------


# roomkit's continuous STT logs this when its stream drops, then opens another:
# the session goes on, so the chat says so rather than showing an error.
_STT_STREAM_DROPPED = "Continuous STT stream error for session %s"
STT_RECONNECT_NOTICE = "Speech recognition dropped and is reconnecting: {cause}"


class VoiceErrorLogHandler(logging.Handler):
    """Intercept ERROR logs from roomkit.voice and emit on the engine signal.

    This lets the UI show STT/TTS connection errors (e.g. "insufficient
    credits") that roomkit catches internally and retries silently.  A
    streaming STT that dropped is a notice: roomkit reconnects it.
    Debounces repeated identical messages.
    """

    def __init__(self, engine: Engine) -> None:
        super().__init__(level=logging.ERROR)
        self._engine_ref: weakref.ref = weakref.ref(engine)
        self._last_msg = ""

    def reset(self) -> None:
        """Clear the debounce state so the next error is guaranteed to emit.

        Called by ``Engine.stop()`` so errors from a new session aren't
        debounced against stale messages from the previous one.
        """
        self._last_msg = ""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            engine = self._engine_ref()
            if engine is None or engine.state != EngineState.ACTIVE:
                return
            msg = record.getMessage()
            # Extract the root cause from the traceback if present
            if record.exc_info and record.exc_info[1]:
                cause = str(record.exc_info[1])
                # Use the exception message — more user-friendly
                msg = cause
            # Debounce identical messages
            if msg == self._last_msg:
                return
            self._last_msg = msg
            if record.msg == _STT_STREAM_DROPPED:
                engine.session_notice.emit(STT_RECONNECT_NOTICE.format(cause=msg))
            else:
                engine.error_occurred.emit(msg)
            # Voice errors (especially TTS WebSocket disconnects) can leave
            # orphaned anyio timer callbacks in qasync → 100% CPU.
            # Schedule a lightweight cleanup (timers only — FDs still needed).
            try:
                loop = asyncio.get_running_loop()
                loop.call_later(0.5, lambda: cleanup_stale_fds(timers_only=True))
            except RuntimeError:
                pass  # no running loop (called from non-main thread)
        except Exception:
            pass
