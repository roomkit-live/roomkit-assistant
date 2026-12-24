"""MainWindow lifecycles: what must survive a teardown, and what must go."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QLabel
from shiboken6 import isValid

import roomkit_assistant.widgets.main_window as main_window_mod
from roomkit_assistant.conversations import Conversation, ConversationStore
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.tool_events import ToolCall, ToolResult
from roomkit_assistant.widgets.main_window import MainWindow
from roomkit_assistant.widgets.settings import SettingsPanel


def _flush_deletes() -> None:
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.fixture
def window(qapp):
    w = MainWindow()
    yield w
    w.deleteLater()
    _flush_deletes()


def test_home_returns_after_live_with_no_idle_audio_meter(window):
    assert not window._chat._empty_state.isHidden()
    assert window._vu.isHidden()
    window._chat.clear()

    window._on_state_changed(EngineState.ACTIVE)
    assert not window._vu.isHidden()
    assert window._chat._empty_state.isHidden()

    window._on_state_changed(EngineState.IDLE)
    assert window._vu.isHidden()
    assert not window._chat._empty_state.isHidden()


# -- Settings dialog -----------------------------------------------------------


def test_a_closed_settings_dialog_is_destroyed(window, monkeypatch):
    opened: list[SettingsPanel] = []

    class _ClosesAtOnce(SettingsPanel):
        def exec(self) -> int:
            opened.append(self)
            self.reject()
            return 0

    monkeypatch.setattr(main_window_mod, "SettingsPanel", _ClosesAtOnce)

    window.show()
    window._header._history.click()
    drawer = window._history.drawer
    drawer._search.setText("Montréal")
    drawer._settings.click()
    _flush_deletes()

    assert len(opened) == 1
    assert not isValid(opened[0])
    assert drawer.isVisible() and drawer._search.text() == "Montréal"
    assert not window._controls.isEnabled()


# -- idle hang-up notice -------------------------------------------------------


def _chat_texts(window: MainWindow) -> list[str]:
    layout = window._chat._layout
    widgets = (layout.itemAt(i).widget() for i in range(layout.count()))
    return [w.text() for w in widgets if isinstance(w, QLabel) and w.isVisibleTo(window)]


def test_the_idle_hangup_reason_outlives_the_session_end(window):
    reason = "Session closed after 15 s of silence."

    window._on_session_timed_out(reason)
    assert reason in _chat_texts(window)

    window._on_state_changed(EngineState.IDLE)  # the chat resets here
    _flush_deletes()

    assert reason in _chat_texts(window)


def test_an_ordinary_session_end_leaves_no_stale_notice(window):
    window._on_session_timed_out("Session closed after 15 s of silence.")
    window._on_state_changed(EngineState.IDLE)

    window._on_state_changed(EngineState.IDLE)  # the next session ends normally

    assert "Session closed after 15 s of silence." not in _chat_texts(window)


# -- start while the engine is busy ---------------------------------------------


def test_a_toggle_while_stopping_keeps_the_chat(window, monkeypatch):
    # The engine refuses a start until it is IDLE or ERROR; the chat must not
    # be wiped for a start that never happens.
    window._chat.add_info("Last answer before the stop")
    monkeypatch.setattr(type(window._engine), "state", property(lambda _e: EngineState.STOPPING))

    window.toggle_session()

    assert "Last answer before the stop" in _chat_texts(window)


# -- MCP Apps ------------------------------------------------------------------


class _FakeAppWidget:
    """Stands in for MCPAppWidget (a QWebEngineView) and records what it gets."""

    def __init__(self) -> None:
        self.tool_call_requested = _FakeSignal()
        self.results: list[str] = []
        self.responses: list[tuple] = []

    def send_tool_input(self, _arguments) -> None:
        pass

    def send_tool_result(self, result: str) -> None:
        self.results.append(result)

    def send_tool_call_response(self, *response) -> None:
        self.responses.append(response)


class _FakeSignal:
    def connect(self, _slot) -> None:
        pass


class _SlowMCP:
    """read_resource() lets *during_load* run while the HTML is "loading"."""

    def __init__(self, during_load) -> None:
        self._during_load = during_load

    async def read_resource(self, _name, _uri) -> str:
        self._during_load()
        return "<html></html>"


@pytest.fixture
def inserted_apps(window, monkeypatch) -> list[_FakeAppWidget]:
    """The MCP App widgets the chat is asked to show, in an active session."""
    inserted: list[_FakeAppWidget] = []

    def attach_app(*_args):
        inserted.append(_FakeAppWidget())
        return inserted[-1]

    monkeypatch.setattr(window._chat, "attach_app", attach_app)
    window._engine._state = EngineState.ACTIVE
    return inserted


def _end_session(window: MainWindow) -> None:
    window._engine._state = EngineState.IDLE
    window._on_state_changed(EngineState.IDLE)


async def test_an_app_loaded_after_the_session_ended_is_not_shown(window, inserted_apps):
    window._engine._clients.mcp = _SlowMCP(lambda: _end_session(window))
    call = ToolCall("one", "chart", "{}", "ui://chart", "viz")
    window._chat.add_tool_call(call)

    await window._tool_activity.load_app(call)

    assert inserted_apps == []
    assert window._tool_activity.widgets == {}


async def test_an_app_loaded_while_the_session_runs_is_shown(window, inserted_apps):
    window._engine._clients.mcp = _SlowMCP(lambda: None)
    call = ToolCall("one", "chart", "{}", "ui://chart", "viz")
    window._chat.add_tool_call(call)

    await window._tool_activity.load_app(call)

    assert len(inserted_apps) == 1
    assert window._tool_activity.widgets["one"] is inserted_apps[0]


async def test_tool_activity_reports_failure_without_the_payload(window, caplog):
    caplog.set_level("INFO", logger="roomkit_assistant.activity")
    window._engine._state = EngineState.ACTIVE
    call = ToolCall("one", "get_weather", '{"city":"private address"}')
    window._tool_activity.started(call)
    window._tool_activity.finished(ToolResult(call.id, "failed", '{"error":"private result"}'))
    assert caplog.messages == ["Calling tool get_weather", "Tool get_weather failed"]


async def test_result_before_app_load_reaches_only_its_own_invocation(window, inserted_apps):
    calls = [ToolCall(str(i), "chart", "{}", "ui://chart", "viz") for i in range(2)]
    for call in calls:
        window._chat.add_tool_call(call)
    window._tool_activity.finished(ToolResult("1", "completed", '{"result": "second"}'))
    window._engine._clients.mcp = _SlowMCP(lambda: None)
    for call in calls:
        await window._tool_activity.load_app(call)
    assert inserted_apps[0].results == []
    assert inserted_apps[1].results == ['{"result": "second"}']
    window._tool_activity.finished(ToolResult("0", "failed", '{"error": "first"}'))
    assert inserted_apps[0].results == ['{"error": "first"}']
    assert len(window._tool_activity.widgets) == 2


async def test_cleared_call_cannot_attach_to_replacement_session(window, inserted_apps):
    call = ToolCall("old", "chart", "{}", "ui://chart", "viz")
    window._chat.add_tool_call(call)
    window._engine._clients.mcp = _SlowMCP(window._chat.clear)
    await window._tool_activity.load_app(call)
    assert inserted_apps == []
    window._tool_activity.finished(ToolResult("old", "completed", "{}"))
    assert window._chat.tool_call("old") is None


async def test_interactive_output_failure_preserves_tool_result(window, inserted_apps):
    def fail():
        raise RuntimeError("resource unavailable")

    call = ToolCall("one", "chart", "{}", "ui://chart", "viz")
    row = window._chat.add_tool_call(call)
    window._engine._clients.mcp = _SlowMCP(fail)
    window._tool_activity.finished(ToolResult(call.id, "completed", "42"))
    await window._tool_activity.load_app(call)
    assert inserted_apps == []
    assert row.result.text == "42"


async def test_a_new_session_forgets_the_previous_app_widgets(window, monkeypatch):
    stale = _FakeAppWidget()
    window._tool_activity.widgets["chart"] = stale

    async def start(*_args, **_kwargs):
        pass

    monkeypatch.setattr(window._engine, "start", start)
    window._on_start()  # clears the chat, stale widget included
    await asyncio.sleep(0)  # let the (fake) engine start run
    window._tool_activity.finished(ToolResult("chart", "completed", "{}"))

    assert stale.results == []


async def test_an_app_request_queued_before_teardown_cannot_run_in_a_new_session(
    window, monkeypatch
):
    from unittest.mock import AsyncMock

    handler = AsyncMock()
    monkeypatch.setattr(window._engine, "handle_app_tool_call", handler)
    window._engine._state = EngineState.ACTIVE
    await window._tool_activity.proxy_call("req", "chart", {}, "cleared-call", "viz")
    handler.assert_not_awaited()


async def test_app_data_is_saved_when_received_and_unchanged_polling_does_not_autosave(
    window, inserted_apps, monkeypatch
):
    from unittest.mock import AsyncMock, Mock

    call = ToolCall("roll", "roll_dice", "{}", "ui://dice", "Dice")
    row = window._chat.add_tool_call(call)
    window._engine._clients.mcp = _SlowMCP(lambda: None)
    await window._tool_activity.load_app(call)
    changed = Mock()
    monkeypatch.setattr(window._history, "changed", changed)
    monkeypatch.setattr(window._engine, "handle_app_tool_call", AsyncMock(return_value="11"))
    for request_id in ("first", "poll"):
        await window._tool_activity.proxy_call(
            request_id, "get_screen_data", {"view": "dice"}, "roll", "Dice"
        )
    changed.assert_called_once()
    assert row.app_results.lookup("get_screen_data", {"view": "dice"}) == "11"
    assert inserted_apps[0].responses == [("first", "11"), ("poll", "11")]


async def test_late_app_data_cannot_overwrite_a_reopened_view(window, inserted_apps, monkeypatch):
    call = ToolCall("roll", "roll_dice", "{}", "ui://dice", "Dice")
    row = window._chat.add_tool_call(call)
    window._engine._clients.mcp = _SlowMCP(lambda: None)
    await window._tool_activity.load_app(call)
    original = inserted_apps[0]

    async def replace(*_):
        window._tool_activity.widgets["roll"] = _FakeAppWidget()
        return "late response"

    monkeypatch.setattr(window._engine, "handle_app_tool_call", replace)
    await window._tool_activity.proxy_call(
        "request", "get_screen_data", {"view": "dice"}, "roll", "Dice"
    )
    assert row.app_results.snapshot() == []
    assert original.responses == []
    assert window._tool_activity.widgets["roll"].responses == []


def test_the_chat_holds_no_native_window(window):
    """MCP Apps render through a QQuickWidget, which breaks under a native
    ancestor (QTBUG-40765): the conversation area went blank, or showed a
    shifted copy of the window, mid-session."""
    chat = window._chat
    for widget in (chat.widget(), chat.viewport(), chat, window):
        assert not widget.testAttribute(Qt.WA_NativeWindow)


# -- the window closed to the tray ---------------------------------------------


async def test_a_window_shown_again_from_the_tray_works_as_before(window, monkeypatch):
    # Closing marked it closed for good: dictation into other apps stayed
    # refused, and Settings no longer opened from a typed conversation.
    blocked = []
    monkeypatch.setattr(window._stt, "set_start_blocked", blocked.append)
    window.show()
    window.close()
    assert blocked[-1] == ""  # dictation runs from the tray, window closed

    window.show()
    assert not window._closed
    window._engine._set_state(EngineState.READY)
    opened = []
    assert window._finish_text_session(lambda: opened.append(True))
    await asyncio.wait_for(window._request_task, 5)
    await asyncio.sleep(0)
    assert opened == [True]


async def test_quitting_from_the_tray_saves_and_stops(window, monkeypatch):
    # A window already closed gets no closeEvent when the app quits.
    stopped = []

    async def shutdown():
        stopped.append(True)

    monkeypatch.setattr(window._engine, "shutdown", shutdown)
    window._history.prepare({})
    window._chat.add_transcription("Said just before quitting", "user", True)

    await window.shutdown()

    assert stopped == [True]
    saved = window._history.store.get(window._history.current.id)
    assert saved.entries[0]["text"] == "Said just before quitting"


def test_a_wake_phrase_that_opens_nothing_lets_the_next_one_be_heard(window, monkeypatch):
    # The listener stands down as it hears the phrase; refused, the start left
    # it deaf until a session was opened by hand.
    heard = []
    window.no_session_opened.connect(lambda: heard.append(True))
    monkeypatch.setattr(main_window_mod, "busy_reason", lambda: "A component is being installed.")

    window.start_from_wake_word("mark")

    assert heard == [True]
    assert window._engine.state == EngineState.IDLE


# -- Quitting ------------------------------------------------------------------


@pytest.mark.parametrize("fault", ["fails", "hangs"])
@pytest.mark.parametrize(
    "service",
    ["assistant_mode", "_alerts", "skill_tasks", "follow_ups", "whatsapp_chat", "event_sources"],
)
async def test_a_service_that_cannot_stop_does_not_keep_the_session_open(
    window, monkeypatch, caplog, service, fault
):
    monkeypatch.setattr(main_window_mod, "_SERVICES_TIMEOUT", 0.05)
    closed = AsyncMock()
    monkeypatch.setattr(window._engine, "shutdown", closed)
    history = window._history
    history.current = Conversation(persistent=True)
    window._chat.add_transcription("last words", "user", True)

    async def stop() -> None:
        if fault == "fails":
            raise OSError("disk")
        await asyncio.Event().wait()

    name = "shutdown" if service == "assistant_mode" else "stop"
    monkeypatch.setattr(getattr(window, service), name, stop)

    await window.shutdown()

    closed.assert_awaited_once()
    assert ConversationStore().get(history.current.id) is not None
    assert ("failed" if fault == "fails" else "Quitting before") in caplog.text
