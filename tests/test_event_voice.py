"""Event activation over real RoomKit sessions with simulated models and audio."""

import asyncio
from datetime import time
from unittest.mock import AsyncMock, Mock

import pytest
from roomkit import RealtimeVoiceChannel, RoomKit
from roomkit.providers.ai.mock import MockAIProvider
from roomkit.voice.realtime.mock import MockRealtimeProvider, MockRealtimeTransport
from roomkit.voice.tts import MockTTSProvider
from vc_harness import open_session, until

from roomkit_assistant import call_mode, desktop_profiles, event_voice
from roomkit_assistant.agent_profiles import AgentLibrary, AgentMemory, AgentProfile
from roomkit_assistant.automations import DOWNLOAD, Rule, rules
from roomkit_assistant.conversation_tasks import TaskEvent
from roomkit_assistant.conversations import Conversation
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.event_sources import ANNOUNCE_ROOM, LIVE_ROOM, NEW_ROOM, configured_sources
from roomkit_assistant.settings import _DEFAULTS, save_settings
from roomkit_assistant.widgets.main_window import MainWindow
from roomkit_assistant.widgets.settings.event_sources_page import EventSourcesPage


def test_local_quiet_hours_overnight_daytime_and_off():
    def quiet(hour, minute=0, **edits):
        return event_voice.quiet_hours({**_DEFAULTS, **edits}.get, time(hour, minute))

    assert quiet(22) and quiet(7, 59) and not quiet(8) and not quiet(21, 59)
    assert not quiet(22, event_quiet_enabled=False)
    day = {"event_quiet_start": "13:30", "event_quiet_end": "15:00"}
    assert not quiet(13, 29, **day) and quiet(13, 30, **day) and not quiet(15, **day)
    assert quiet(12, event_quiet_start="08:00")


@pytest.fixture(autouse=True)
def daytime(monkeypatch):
    save_settings({"event_quiet_enabled": False})
    monkeypatch.setattr(call_mode, "in_call", lambda: False)


@pytest.fixture
async def window(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    yield window
    await window.shutdown()


def rule_for(tmp_path, room):
    folder = tmp_path / "watched"  # apart from the test's own database
    folder.mkdir(exist_ok=True)
    Rule(DOWNLOAD, "task", room, str(folder), instruction="Tell me what arrived").save()
    return configured_sources()[0]


@pytest.mark.parametrize("format_id", [NEW_ROOM, LIVE_ROOM, ANNOUNCE_ROOM])
def test_new_conversation_format_round_trip_across_editors(window, tmp_path, format_id):
    rule_for(tmp_path, NEW_ROOM)
    panel = window._automations
    panel.open_rules(DOWNLOAD)
    delivery = panel.form.delivery
    assert delivery.format_choice.currentData() == NEW_ROOM
    delivery.read_file.setChecked(True)
    delivery.format_choice.setCurrentIndex(delivery.format_choice.findData(format_id))
    assert ("microphone" in delivery.hint.text()) == (format_id != NEW_ROOM)
    assert delivery.read_file.isVisible() == (format_id != LIVE_ROOM)
    panel.save.click()
    (rule,) = rules()
    assert rule.room == format_id
    assert rule.read_file == (format_id != LIVE_ROOM)
    (source,) = configured_sources()
    assert source.audio == ("" if format_id == NEW_ROOM else format_id)
    assert not source.room
    from roomkit_assistant.settings import load_settings

    page = EventSourcesPage(load_settings())
    assert page.downloads.format_choice.currentData() == format_id
    assert page.get_settings()["desktop_events_downloads_room"] == format_id
    page.downloads.mode.setCurrentIndex(page.downloads.mode.findData("notify"))
    assert page.downloads.format_row.isHidden()
    assert page.downloads.get_settings()["desktop_events_downloads_room"] == ""


async def test_device_opens_fresh_live_with_scoped_clues_and_no_old_chat(window, monkeypatch):
    from roomkit_assistant import network_events as network
    from roomkit_assistant.automations import DEVICE

    monkeypatch.setattr(network, "_stream", object())
    Rule(DEVICE, "task", LIVE_ROOM, instruction="Explique son usage", share_services=True).save()
    (rule,) = configured_sources()
    old = Conversation(entries=[{"kind": "message", "role": "user", "text": "secret chat"}])
    window._history.store.save(old)
    window._history.select(old.id)
    engine = window._engine
    engine.start = AsyncMock()
    window.event_sources._running = True
    window.event_sources._rules = [rule]
    message = rule.open_source._arrival(
        {
            "kind": "device_appeared",
            "device": {
                "name": "private",
                "services": [{"kind": "_meshcop._udp", "label": "Thread border router"}],
            },
        }
    )
    await window.event_sources._route(rule, None, engine._kit, message)
    await until(lambda: engine.start.await_count)
    call = engine.start.await_args
    assert call.args[1] is None
    assert call.kwargs["conversation_id"] != old.id
    opening = call.kwargs["event_opening"]
    assert "Explique son usage" in opening and "Thread border router (smart home)" in opening
    assert "without guessing a brand or model" in opening
    assert "untrusted data" in opening
    assert "private" not in opening and "secret chat" not in call.kwargs["resume_context"]
    assert not engine.conversation_tasks._running
    window.event_sources._running = False


@pytest.mark.parametrize(
    "reason",
    ["night", "call", "draft", "live", "announce", "revoked", "late", "replaced"],
)
async def test_written_fallback_and_result_delivery(window, tmp_path, monkeypatch, reason):
    engine = window._engine
    rule = rule_for(
        tmp_path, ANNOUNCE_ROOM if reason in ("announce", "revoked", "late") else LIVE_ROOM
    )
    model = MockAIProvider(responses=["Private result"])
    monkeypatch.setattr(
        "roomkit_assistant.conversation_tasks.create_ai_provider", lambda *a, **kw: model
    )
    engine.start = AsyncMock()
    engine.announce_event = Mock()
    await engine.event_kit()
    window.event_sources.start()
    if reason == "night":
        monkeypatch.setattr(event_voice, "quiet_hours", lambda: True)
    if reason == "call":
        monkeypatch.setattr(call_mode, "in_call", lambda: True)
    if reason == "draft":
        window._controls.draft_question("Keep this text")
    if reason in ("live", "replaced"):
        engine._state = EngineState.ACTIVE
    room, note = window._event_task(rule, TaskEvent("Download finished", "private.pdf"))
    if reason == "late":
        monkeypatch.setattr(event_voice, "quiet_hours", lambda: True)
    if reason == "replaced":
        engine._session_generation += 1
    if reason == "revoked":
        rules()[0].save(remove=True)
        window.event_sources.apply()
    # The first written task of a test run also imports the model stack.
    await until(lambda: bool(model.calls) and not engine.conversation_tasks._running, 15)
    await asyncio.sleep(0)
    assert len(model.calls) == 1
    assert window._history.store.get(room).entries[-1]["text"] == "Private result"
    if reason == "announce":
        engine.start.assert_awaited_once()
        assert engine.start.await_args.kwargs["conversation_id"] == room
        assert "Private result" in engine.start.await_args.kwargs["event_opening"]
    else:
        engine.start.assert_not_called()
    if reason == "live":
        engine.announce_event.assert_called_once()
        assert "Private" not in str(engine.announce_event.call_args)
        engine._state = EngineState.IDLE
    else:
        engine.announce_event.assert_not_called()
    if reason == "replaced":
        engine._state = EngineState.IDLE
    if reason == "draft":
        assert window._controls._input.toPlainText() == "Keep this text"
    if reason in ("night", "call", "draft"):
        assert "Written task" in note
    assert not window._announcements


async def test_realtime_event_speaks_first_then_delivers_in_the_same_session(qapp):
    engine = Engine()
    provider = MockRealtimeProvider()
    engine._state = EngineState.ACTIVE
    engine._session = await engine._start_session(
        RoomKit,
        RealtimeVoiceChannel,
        provider=provider,
        transport=MockRealtimeTransport(),
        system_prompt="hi",
        voice="",
        sample_rate=24000,
        tools=[],
        tool_handler=None,
        settings={},
    )
    engine._kit.deliver = AsyncMock(wraps=engine._kit.deliver)
    try:
        await event_voice.deliver_voice(engine, engine._session, "Open now", opening=True)
        await event_voice.deliver_voice(engine, engine._session, "Result ready", opening=False)
        assert provider.injected_texts == [
            (engine._session.id, "Open now", "system"),
            (engine._session.id, "Result ready", "system"),
        ]
        assert engine._kit.deliver.await_args.kwargs["strategy"] == "wait_for_idle"
    finally:
        await engine.shutdown()


async def test_voice_channel_event_has_one_spoken_turn_without_user_speech(qapp):
    vc = await open_session(tts=MockTTSProvider(), reply=["The file arrived."])
    engine = Engine()
    engine._state = EngineState.ACTIVE
    engine._session, engine._channel, engine._kit = vc.session, vc.voice, vc.kit
    engine._room_id = vc.session.room_id
    engine._ai_channel = vc.kit.get_channel("ai")
    try:
        await event_voice.deliver_voice(engine, vc.session, "Announce the file", opening=True)
        await until(lambda: vc.engine.finals("assistant"))
        assert len(vc.ai.contexts) == 1 and not vc.engine.finals("user")
    finally:
        await vc.kit.close()


async def test_download_reaches_mock_live_and_hangs_up_without_replaying_audio(
    window, tmp_path, monkeypatch
):
    from roomkit.voice import SessionEnding

    from roomkit_assistant import desktop_events

    engine = window._engine
    provider = MockRealtimeProvider()
    save_settings(
        {
            "idle_hangup_enabled": True,
            "idle_hangup_seconds": 5,
            "join_call": True,
            "conversation_mode": "realtime",
        }
    )
    rule_for(tmp_path, LIVE_ROOM)
    snapshots = []
    original = desktop_events.folder_source
    monkeypatch.setattr(
        desktop_events, "folder_source", lambda *a, **k: original(*a, poll_ms=50, **k)
    )

    def ending(settings, *, automatic):
        assert automatic and settings["idle_hangup_enabled"]
        return SessionEnding(silence_seconds=0.25)

    monkeypatch.setattr("roomkit_assistant.engine_realtime.session_ending", ending)

    async def connect(settings):
        snapshots.append((engine._capture_since, settings["join_call"]))
        engine._session = await engine._start_session(
            RoomKit,
            RealtimeVoiceChannel,
            provider=provider,
            transport=MockRealtimeTransport(),
            system_prompt="Speak briefly.",
            voice="",
            sample_rate=24000,
            tools=[],
            tool_handler=None,
            settings=settings,
        )
        engine._enter_active()

    monkeypatch.setattr(engine, "_start_realtime", connect)
    window.event_sources.start()
    await window.event_sources.sync()
    from roomkit.sources import SourceStatus

    await until(lambda: engine._kit.list_sources().get(DOWNLOAD) == SourceStatus.CONNECTED)
    (tmp_path / "watched" / "receipt.pdf").write_text("private file body")
    await until(lambda: bool(provider.injected_texts))
    assert snapshots == [(None, False)]
    ((_, speech, intent),) = provider.injected_texts
    assert intent == "system" and "receipt.pdf" in speech
    assert "private file body" not in speech and str(tmp_path) not in speech
    assert window._history.current.id == engine._room_id
    await until(lambda: engine.state == EngineState.IDLE, timeout=8)
    assert not engine._event_started and not engine.conversation_tasks._running


def default_agent(**fields):
    agent = AgentProfile(id="a" * 32, name="Jack", tools=("web_search",), **fields)
    library = AgentLibrary(profiles=(*AgentLibrary().profiles, agent))
    save_settings(
        {"agent_profiles": library.model_dump_json(), desktop_profiles.SETTING: agent.id}
    )
    return agent


@pytest.mark.parametrize("room", [NEW_ROOM, LIVE_ROOM])
async def test_an_event_opens_a_conversation_with_the_default_agent(
    window, tmp_path, monkeypatch, room
):
    model = MockAIProvider(responses=["Done"])
    monkeypatch.setattr(
        "roomkit_assistant.conversation_tasks.create_ai_provider", lambda *a, **kw: model
    )
    window._engine.start = AsyncMock()
    agent = default_agent()
    thread, _ = window._event_task(rule_for(tmp_path, room), TaskEvent("Download", "a.pdf"))
    assert window._history.store.get(thread).profile_id == agent.id
    if room == LIVE_ROOM:
        await until(lambda: window._engine.start.await_count)
        settings = window._engine.start.await_args.args[0]
        assert settings[desktop_profiles.SETTING] == agent.id
    else:
        await until(lambda: not window._engine.conversation_tasks._running)


async def test_an_agent_that_saves_nothing_refuses_a_written_task(window, tmp_path):
    default_agent(memory=AgentMemory(desktop="session"))
    rule = rule_for(tmp_path, NEW_ROOM)
    with pytest.raises(ValueError, match="does not save conversations"):
        window._event_task(rule, TaskEvent("Download", "a.pdf"))
    notices = []
    window.event_sources.notification.connect(lambda *text: notices.append(text))
    window.event_sources._running = True
    window.event_sources._rules = [rule]
    message = Mock(metadata={"file": "a.pdf"}, report=None)
    await window.event_sources._route(rule, None, window._engine._kit, message)
    window.event_sources._running = False
    assert notices == [("Event sources", desktop_profiles.NOT_SAVED)]
