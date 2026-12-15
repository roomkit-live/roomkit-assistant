"""Use a real clock tool and the Qt carousel without any network requests."""

import asyncio
import json
from datetime import UTC, datetime

import pytest
from PySide6.QtCore import QDateTime

from roomkit_assistant.cards.world_clock.model import WorldClock
from roomkit_assistant.cards.world_clock.reading import CalendarDay, ClockBoard, live_readings
from roomkit_assistant.clock_tools import ClockTools
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.widgets.main_window import MainWindow

pytest.importorskip("roomkit_tools.clock")


class FixedClock:
    def unix_timestamp(self):
        return int(datetime(2026, 1, 1, 1, 30, tzinfo=UTC).timestamp())

    def timezone(self):
        return "America/Toronto"


@pytest.fixture
async def window(qtbot):
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w._header.assistant.click()
    try:
        await w._engine._setup_tools({"disabled_tools": '["web_search", "web_fetch"]'})
        w._engine._set_state(EngineState.ACTIVE)
        yield w
    finally:
        w._engine._set_state(EngineState.IDLE)
        w.assistant_mode.snapshots.clear()
        await w._engine._cleanup()


async def test_same_slot_for_live_clock_conversion_and_calendar(window):
    call = window._engine._handle_tool_call
    deck = window.assistant_mode.home.carousel
    result = await call("get_current_time", {"timezone": "Tokyo"})
    assert json.loads(result)["timezone"] == "Asia/Tokyo"
    button = deck.cards["card:world_clock"]
    assert isinstance(button.data, ClockBoard)
    assert "Tokyo" in button.accessibleName()
    response = await call(
        "get_current_time",
        {"timezone": "Montréal", "compare": ["Paris", "Tokyo", "Asia/Kathmandu"]},
    )
    assert len(json.loads(response)["compare"]) == 3
    assert len(button.data.readings()) == 4
    assert "Montréal" in button.accessibleName()
    assert "UTC+05:45" in button.accessibleName()
    assert not button.grab().isNull()

    converted = await call(
        "convert_time",
        {
            "time": "14:00",
            "from_timezone": "Montreal",
            "to_timezone": "Tokyo",
            "date": "2026-03-09",
        },
    )
    assert json.loads(converted)["destination"]["day_offset"] == 1
    assert button.data.fixed[1].time == "03:00"
    assert button.data.fixed[1].shift == "+1 day"
    button.tick()
    assert "03:00" in button.accessibleName()
    assert not button.grab().isNull()
    button.dismiss.click()
    await call("show_card", {"type": "world_clock", "action": "reopen"})
    assert deck.cards["card:world_clock"] is button
    assert button.data.fixed[1].time == "03:00"

    info = await call("get_date_info", {"date": "2025-12-31", "timezone": "Toronto"})
    assert json.loads(info)["week_year"] == 2026
    assert isinstance(button.data, CalendarDay)
    assert "Week 1 of 2026" in button.accessibleName()
    assert list(deck.cards) == ["card:world_clock"] and not button.grab().isNull()


def test_live_date_and_offset_update_from_a_single_instant():
    places = (
        WorldClock(location="Toronto", timezone="America/Toronto"),
        WorldClock(location="Tokyo", timezone="Asia/Tokyo"),
    )

    def at(stamp):
        return live_readings(
            places, QDateTime.fromSecsSinceEpoch(int(datetime.fromisoformat(stamp).timestamp()))
        )

    assert at("2026-03-08T06:59:00Z")[0].time == "01:59"
    after = at("2026-03-08T07:00:00Z")[0]
    assert after.time == "03:00" and after.utc_offset == "-04:00"
    assert at("2026-01-01T14:59:00Z")[1].day_offset == 0
    assert at("2026-01-01T15:00:00Z")[1].day_offset == 1
    places = tuple(reversed(places))
    assert [r.day_offset for r in at("2026-01-01T15:00:00Z")] == [0, -1]


async def test_error_retains_last_good_reading(window):
    call = window._engine._handle_tool_call
    await call("get_current_time", {"timezone": "Paris"})
    button = window.assistant_mode.home.carousel.cards["card:world_clock"]
    current = button.data
    response = await call(
        "convert_time",
        {"time": "02:30", "date": "2026-03-08", "from_timezone": "Toronto", "to_timezone": "UTC"},
    )
    assert "does not exist" in json.loads(response)["error"]
    assert button.data is current
    assert "error" in json.loads(await call("get_current_time", {"timezone": "No/Such_Zone"}))
    assert button.data is current


async def test_declarations_legacy_names_and_switches(qapp):
    engine = Engine()
    try:
        tools = await engine._setup_tools({"disabled_tools": '["show_card"]'})
        builtin = {item["name"]: item for item in tools.builtin}
        props = builtin["get_current_time"]["parameters"]["properties"]
        assert props["compare"]["type"] == "array" and props["timezone"]["type"] == "string"
        assert "get_date_info" in builtin and "get_current_date" not in builtin
        assert "automatically" not in builtin["convert_time"]["description"]
        engine._set_state(EngineState.ACTIVE)
        shown = []
        engine.card_requested.connect(shown.append)
        assert set(json.loads(await engine._handle_tool_call("get_current_date", {}))) == {
            "date",
            "day",
        }
        assert "time" in json.loads(await engine._handle_tool_call("get_current_time", {}))
        assert not shown
        off = ["get_current_date", "get_current_time", "convert_time"]
        tools = await engine._setup_tools({"disabled_tools": json.dumps(off)})
        names = {tool["name"] for tool in tools.builtin}
        for name in [*off, "get_date_info"]:
            assert name not in names
            assert "error" in await engine._handle_tool_call(name, {})
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


async def test_slow_lookup_does_not_replace_a_later_conversion():
    started, release = asyncio.Event(), asyncio.Event()

    class Deferred:
        async def handler(self, name, args):
            started.set()
            await release.wait()
            return await original.handler(name, args)

    service = ClockTools.create(backend=FixedClock())
    original = service._adapters["get_current_time"]
    service._adapters["get_current_time"] = Deferred()
    shown = []
    pending = asyncio.create_task(service.call("get_current_time", {}, shown.append))
    await asyncio.wait_for(started.wait(), 3)
    await service.call(
        "convert_time",
        {"time": "14:00", "from_timezone": "local", "to_timezone": "Paris"},
        shown.append,
    )
    release.set()
    result = await pending
    assert json.loads(result)["time"] == "20:30:00"
    assert len(shown) == 1 and shown[0].fixed[1].time == "20:00"


async def test_older_tools_keep_local_fallbacks(qapp, monkeypatch):
    monkeypatch.setattr(ClockTools, "create", lambda: None)
    engine = Engine()
    try:
        tools = await engine._setup_tools({})
        names = {t["name"] for t in tools.builtin}
        assert {"get_current_date", "get_current_time"} <= names
        assert "get_date_info" not in names and "convert_time" not in names
        assert "time" in json.loads(await engine._handle_tool_call("get_current_time", {}))
    finally:
        await engine._cleanup()


async def test_turn_clock_refreshes_only_the_current_room_without_a_card():
    from types import SimpleNamespace

    from roomkit.providers.ai import AIMessage

    from roomkit_assistant.clock_context import register_clock_context

    class Session:
        callback = None

        def hook(self, *args, **kwargs):
            def remember(callback):
                self.callback = callback
                return callback

            return remember

    class Ticking(FixedClock):
        instant = FixedClock().unix_timestamp()

        def unix_timestamp(self):
            return self.instant

    clock = Ticking()
    engine = SimpleNamespace(
        _services=SimpleNamespace(clocks=ClockTools.create(backend=clock)),
        _room_id="active",
        _disabled_tools=frozenset(),
        in_call=False,
        _event_started=False,
    )
    session = Session()
    register_clock_context(session, engine)

    async def note(room):
        ai = SimpleNamespace(messages=[AIMessage(role="user", content="hello")])
        await session.callback(
            SimpleNamespace(ai_context=ai), SimpleNamespace(room=SimpleNamespace(id=room))
        )
        return ai.messages[0].content

    assert "2025-12-31 20:30" in await note("active")
    clock.instant += 4 * 3600
    assert "2026-01-01 00:30" in await note("active")
    assert await note("task") == "hello"
    for disabled in ("get_current_date", "get_current_time"):
        engine._disabled_tools = frozenset({disabled})
        disabled_session = Session()
        register_clock_context(disabled_session, engine)
        assert disabled_session.callback is None
    engine._services.clocks = None
    assert await note("active") == "hello"


async def test_realtime_starts_on_the_local_date_after_utc_midnight(qapp, monkeypatch):
    from roomkit.voice.realtime import MockRealtimeProvider, MockRealtimeTransport

    from roomkit_assistant.engine_realtime import _RealtimeMedia

    engine = Engine()
    clocks = ClockTools.create(backend=FixedClock())
    monkeypatch.setattr(ClockTools, "create", staticmethod(lambda: clocks))
    provider = MockRealtimeProvider()
    media = _RealtimeMedia(provider, "test", "test", MockRealtimeTransport(), None, None, 24000)
    monkeypatch.setattr(engine, "_build_realtime_media", lambda *_: media)
    cards = []
    engine.card_requested.connect(cards.append)
    try:
        await engine.start(
            {"provider": "gemini", "aec_mode": "none", "conversation_memory": False}
        )
        assert engine.state == EngineState.ACTIVE
        prompt = next(c.args["system_prompt"] for c in provider.calls if c.method == "connect")
        assert prompt.count("2025-12-31 20:30 (America/Toronto, UTC-05:00)") == 1
        assert "2025-12-31" in engine._session_prompt()
        assert not cards and not provider.injected_texts
    finally:
        await engine.shutdown()


@pytest.mark.parametrize("blocked", ["get_current_date", "get_current_time", "event", "call"])
async def test_realtime_respects_clock_privacy(blocked):
    from types import SimpleNamespace

    from roomkit_assistant.clock_context import realtime_clock_note

    engine = SimpleNamespace(
        _services=SimpleNamespace(clocks=ClockTools.create(backend=FixedClock())),
        _disabled_tools=frozenset({blocked}),
        in_call=blocked == "call",
        _event_started=blocked == "event",
    )
    assert await realtime_clock_note(engine) == ""
