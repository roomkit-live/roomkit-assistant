"""Exercise private reads with injected calendars. No real EventKit queries."""

import asyncio
import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from roomkit_assistant import agenda_tools, automation_reminders
from roomkit_assistant.agenda_tools import SETTINGS, AgendaService, Provider
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.toolset import SESSION_TOOLS
from roomkit_assistant.widgets.main_window import MainWindow
from roomkit_assistant.widgets.settings.tools_page import ToolsPage

pytest.importorskip("roomkit_tools.agenda")

CONNECTED = {"calendar_provider": "calendar-a", "reminders_provider": "reminders-b"}
DAY = "2026-11-01"


class Calendar:
    def name(self):
        return "calendar-a"

    async def events(self, date):
        if date != DAY:
            return []
        return [
            {
                "title": "Team review",
                "location": "Private location",
                "start": f"{DAY}T13:00",
                "end": f"{DAY}T14:00",
            },
            {"title": "Conference", "start": DAY, "end": "2026-11-02"},
        ]


class Reminders:
    def name(self):
        return "reminders-b"

    async def reminders(self, date):
        return [{"title": "Return books"}, {"title": "Invoice", "due": f"{DAY}T10:30"}]


@pytest.fixture
def sources(monkeypatch):
    calendar, reminders = Calendar(), Reminders()
    entries = {
        "get_agenda": {"calendar-a": Provider("Calendar A", lambda: calendar)},
        "get_reminders": {"reminders-b": Provider("Reminders B", lambda: reminders)},
    }
    monkeypatch.setattr(agenda_tools, "providers", entries.get)
    monkeypatch.setattr("roomkit_assistant.widgets.settings.agenda_section.providers", entries.get)
    return calendar, reminders


def test_separate_source_selection_and_toggles(qtbot, sources):
    page = ToolsPage(load_settings())
    qtbot.addWidget(page)
    assert not page.agenda.calendar.currentData()
    assert not page.agenda.reminders.currentData()
    page.agenda.calendar.setCurrentIndex(1)
    assert not page.agenda.reminders.currentData()
    page.agenda.reminders.setCurrentIndex(1)
    page.toggles["get_agenda"].click()
    assert not page.agenda.calendar.isEnabled()
    assert page.agenda.reminders.isEnabled()
    save_settings(page.get_settings())
    reloaded = ToolsPage(load_settings())
    qtbot.addWidget(reloaded)
    assert reloaded.agenda.calendar.currentData() == "calendar-a"
    assert reloaded.agenda.reminders.currentData() == "reminders-b"
    assert not reloaded.toggles["get_agenda"].isChecked()


async def test_private_session_updates_each_card_without_recording_entries(qtbot, sources):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window._header.assistant.click()
    engine = window._engine
    activity = []
    engine.tool_started.connect(lambda call: activity.append(call.arguments_json))
    engine.tool_finished.connect(lambda result: activity.append(result.text))
    try:
        tools = await engine._setup_tools(CONNECTED)
        for name in SETTINGS:
            definition = next(t for t in tools.builtin if t["name"] == name)
            assert set(definition["parameters"]["properties"]) == {"date"}
            assert "automatically" in definition["description"]
            assert name in SESSION_TOOLS
        engine._set_state(EngineState.ACTIVE)
        result = await engine._handle_tool_call("get_agenda", {"date": DAY})
        assert json.loads(result)["provider"] == "calendar-a"
        deck = window.assistant_mode.home.carousel
        agenda = deck.cards["card:agenda"]
        assert agenda.data.source == "Calendar A"
        assert [row.value for row in agenda.data.items] == ["All day", "13:00"]
        assert agenda.data.items[1].detail == "Until 14:00 · Private location"
        assert not agenda.grab().isNull()
        result = await engine._handle_tool_call("get_reminders", {})
        assert json.loads(result)["provider"] == "reminders-b"
        reminders = deck.cards["card:reminders"]
        assert reminders.data.items[1].value == "No date"
        await engine._handle_tool_call("get_reminders", {"date": DAY})
        assert deck.cards["card:reminders"] is reminders
        assert len(reminders.data.items) == 1
        assert reminders.data.items[0].value == "10:30"
        await engine._handle_tool_call("get_agenda", {"date": "2026-11-02"})
        assert deck.cards["card:agenda"] is agenda and not agenda.data.items
        for private in (DAY, "Team review", "Return books", "Private location"):
            assert private not in str(activity)
        engine._set_state(EngineState.IDLE)
        assert not deck.cards
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


@pytest.mark.parametrize("case", ["disconnected", "unknown", "off", "joined", "event"])
async def test_unavailable_sources_are_not_offered(case, sources):
    engine = Engine()
    settings = CONNECTED.copy()
    if case == "disconnected":
        settings.clear()
    if case == "unknown":
        settings = dict.fromkeys(SETTINGS.values(), "unknown")
    if case == "off":
        settings["disabled_tools"] = json.dumps(list(SETTINGS))
    if case == "joined":
        engine._call_apps = [("app", "call")]
    if case == "event":
        engine._event_started = True
    try:
        tools = await engine._setup_tools(settings)
        assert not {t["name"] for t in tools.builtin}.intersection(SETTINGS)
        engine._set_state(EngineState.ACTIVE)
        assert "error" in await engine._handle_tool_call("get_agenda", {})
    finally:
        engine._call_apps = []
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


async def test_no_fallback_or_retry_when_access_is_refused(sources):
    from roomkit_tools import AccessRefusedError

    calendar, reminders = sources
    calendar.events = AsyncMock(side_effect=AccessRefusedError("Access denied"))
    reminders.reminders = AsyncMock()
    tool = AgendaService.create("get_agenda", CONNECTED)
    assert "error" in (await tool.call("get_agenda", {"backend": "other"}))[0]
    calendar.events.assert_not_called()
    message, card = await tool.call("get_agenda", {})
    assert "Access denied" in message and "Do not retry" in message and card is None
    calendar.events.assert_awaited_once()
    reminders.reminders.assert_not_called()


async def test_slow_read_does_not_erase_a_newer_card(sources):
    calendar, _ = sources
    started, release = asyncio.Event(), asyncio.Event()

    async def read(date):
        if date == DAY:
            started.set()
            await release.wait()
        return []

    calendar.events = read
    service = AgendaService.create("get_agenda", CONNECTED)
    stale = asyncio.create_task(service.call("get_agenda", {"date": DAY}))
    await started.wait()
    _, latest = await service.call("get_agenda", {"date": "2026-11-02"})
    release.set()
    assert latest is not None and (await stale)[1] is None


async def test_local_automations_only_expose_active_titles_and_due_dates(monkeypatch):
    future = (datetime.now().astimezone() + timedelta(days=3)).replace(hour=9, minute=15)
    day = future.date().isoformat()
    rule = {
        "id": "one",
        "when": {"once": future.isoformat()},
        "label": "Call office",
        "mode": "notify",
        "instruction": "private instruction",
        "room": "private room",
    }
    entries = [rule, dict(rule, id="two", mode="live"), dict(rule, id="three", mode="invalid")]
    monkeypatch.setattr(automation_reminders, "load_setting", lambda _: json.dumps(entries))
    service = AgendaService.create("get_reminders", {"reminders_provider": "automations"})
    result, card = await service.call("get_reminders", {"date": day})
    assert json.loads(result)["reminders"] == [{"title": "Call office", "due": f"{day}T09:15"}]
    assert "private" not in result
    assert card.source == "Local automations"
    _, empty = await service.call("get_reminders", {"date": "today"})
    assert not empty.items


async def test_disabled_cards_still_return_the_selected_result(sources):
    engine = Engine()
    displayed = []
    engine.card_requested.connect(displayed.append)
    try:
        tools = await engine._setup_tools(
            {**CONNECTED, "disabled_tools": '["show_card","get_reminders"]'}
        )
        names = {tool["name"] for tool in tools.builtin}
        assert "get_agenda" in names and "get_reminders" not in names
        engine._set_state(EngineState.ACTIVE)
        result = await engine._handle_tool_call("get_agenda", {"date": DAY})
        assert "Team review" in result
        assert not displayed
    finally:
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


async def test_replacing_session_discards_pending_response(sources):
    calendar, _ = sources
    started, release = asyncio.Event(), asyncio.Event()

    async def read(date):
        started.set()
        await release.wait()
        return await Calendar().events(date)

    calendar.events = read
    engine = Engine()
    displayed = []
    engine.card_requested.connect(displayed.append)
    try:
        await engine._setup_tools(CONNECTED)
        engine._set_state(EngineState.ACTIVE)
        pending = asyncio.create_task(engine._handle_tool_call("get_agenda", {"date": DAY}))
        await asyncio.wait_for(started.wait(), 3)
        engine._setup_agenda(CONNECTED, [], frozenset())
        release.set()
        result = await pending
        assert "error" in result and "Team review" not in result
        assert not displayed
    finally:
        release.set()
        engine._set_state(EngineState.IDLE)
        await engine._cleanup()


def test_connection_guidance_only_for_missing_sources(qapp, sources):
    engine = Engine()
    settings = {**CONNECTED, "calendar_provider": ""}
    prompt = engine._compose_session_prompt(settings)
    assert "Calendar provider" in prompt
    assert "Reminders provider" not in prompt
    assert "Settings → Tools & Skills → Built-in tools → Calendar and reminders" in prompt
    assert "Calendar provider" not in engine._compose_session_prompt(CONNECTED)
    off = {**settings, "disabled_tools": '["get_agenda"]'}
    assert "Calendar provider" not in engine._compose_session_prompt(off)
    # "Join a call" may stay on: only a session that joined one is no longer personal.
    waiting = {**settings, "join_call": True}
    assert "Calendar provider" in engine._compose_session_prompt(waiting)
    engine._call_apps = [("com.example.meet", "Meet")]
    assert "Calendar provider" not in engine._compose_session_prompt(waiting)
    engine._call_apps = []
    engine._event_started = True
    assert "Calendar provider" not in engine._compose_session_prompt(settings)
