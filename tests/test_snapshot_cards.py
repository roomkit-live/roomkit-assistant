"""The assistant home receives real tool events. No model account or hardware is needed."""

import json
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QPoint, Qt
from roomkit import MockImageProvider

from roomkit_assistant.cards import snapshots
from roomkit_assistant.cards.gallery.model import Gallery
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.image_generation import ImageStudio
from roomkit_assistant.settings import save_settings
from roomkit_assistant.widgets.main_window import MainWindow

WEATHER = dict(
    location="Montreal",
    period="Today",
    condition="Partly cloudy",
    icon="partly_cloudy",
    temperature=0,
    feels_like=-3,
    unit="C",
    hourly=[dict(label="16:00", temperature=3, icon="sun")],
    daily=[dict(label=f"Day {n}", temperature=n, low=-n, icon="snow") for n in range(7)],
)
ITEMS = [dict(label=label) for label in ("Milk", "Bread", "Fruit", "Tea")]
MEETING = dict(label="Planning", value="9 am", detail="Conference room")
ANSWER = dict(title="Conversion", value="180 °C", detail="356 °F")
RECIPE = dict(title="Tea", steps=["Heat water", "Steep tea"])
ROUTE = dict(origin="City", destination="Station", value="10 min", detail="Walking")


@pytest.fixture
def window(qtbot):
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w._header.assistant.click()
    w._engine._set_state(EngineState.ACTIVE)
    yield w
    w._engine._set_state(EngineState.IDLE)
    w.assistant_mode.snapshots.clear()


async def show(window, kind, **data):
    result = await window._engine._handle_tool_call("show_card", {"type": kind, "data": data})
    assert json.loads(result)["id"] == kind
    view = window.assistant_mode.home.carousel.cards[f"card:{kind}"]
    assert not view.grab().isNull()
    return view


async def test_percentage_then_conversion_use_the_same_answer_card(window):
    view = await show(window, "answer", title="15 % de 84 $", value="12,60 $")
    deck = window.assistant_mode.home.carousel
    assert deck.selected == "card:answer"
    assert "12,60 $" in view.summary()
    assert await show(window, "answer", title="375 °F", value="190,6 °C") is view
    assert "190,6 °C" in view.summary()


async def test_live_weather_preserves_french_labels_when_refreshing_the_card(window):
    # The shared tool advertises title and GPT-Live included it with weather.
    from roomkit import RealtimeVoiceChannel, RoomKit
    from roomkit.voice.realtime import MockRealtimeProvider, MockRealtimeTransport
    from vc_harness import until

    from roomkit_assistant.cards.tools import SHOW_CARD_TOOL

    engine = window._engine
    deck = window.assistant_mode.home.carousel
    provider = MockRealtimeProvider()
    try:
        session = await engine._start_session(
            RoomKit,
            RealtimeVoiceChannel,
            provider,
            MockRealtimeTransport(),
            "",
            "mock",
            24000,
            [SHOW_CARD_TOOL],
            engine._handle_tool_call,
            settings={"conversation_memory": False},
        )
        data = {
            **WEATHER,
            "location": "Montréal",
            "title": "Météo à Montréal",
            "period": "Aujourd’hui",
        }
        tomorrow = {
            **data,
            "title": "Prévisions",
            "artist": None,
            "items": [],
            "period": "Demain",
            "temperature": -4,
        }
        for i, forecast in enumerate((data, tomorrow)):
            await provider.simulate_tool_call(
                session, str(i), "show_card", {"type": "weather", "data": forecast}
            )
            await until(lambda index=i: len(provider.tool_results) > index)
            assert json.loads(provider.tool_results[i][2])["id"] == "weather"
            assert list(deck.cards) == ["card:weather"]
            if i == 0:
                first = deck.cards["card:weather"]
        assert deck.cards["card:weather"] is first
        assert first.data.temperature == -4 and "Demain" in first.accessibleName()
        assert not first.grab().isNull()
    finally:
        await engine._cleanup()


async def test_repeated_bad_weather_does_not_flood_chat_or_block_good_data(window):
    engine = window._engine
    calls, results = [], []
    engine.tool_started.connect(calls.append)
    engine.tool_finished.connect(results.append)
    for i in range(11):
        data = {**WEATHER, "title": "Weather", "temperature": f"{i} °C"}
        result = json.loads(
            await engine._handle_tool_call("show_card", {"type": "weather", "data": data})
        )
        assert result["display"] == "skipped" and result["retryable"] is False
        assert "Do not retry" in result["instruction"]
        assert ("error" in result) == (i == 0)
    assert len(calls) == len(results) == 1
    assert results[0].status == "failed" and results[0].call_id == calls[0].id
    assert not window.assistant_mode.home.carousel.cards
    await show(window, "weather", title="Weather", **WEATHER)
    assert results[-1].status == "completed"
    assert len(calls) == len(results) == 2


async def test_card_rejection_resets_when_user_speaks_or_session_changes(window):
    engine = window._engine
    bad = {"type": "weather", "data": {}}
    assert "error" in json.loads(await engine._handle_tool_call("show_card", bad))
    engine.user_speaking.emit(True)
    assert "error" in json.loads(await engine._handle_tool_call("show_card", bad))
    engine._set_state(EngineState.IDLE)
    engine._set_state(EngineState.ACTIVE)
    assert "error" in json.loads(await engine._handle_tool_call("show_card", bad))


async def test_weather_pages_follow_up_and_failed_refresh(window):
    deck = window.assistant_mode.home.carousel
    view = await show(window, "weather", **WEATHER)
    assert "0°C" in view.accessibleName() and "16:00" in view.accessibleName()
    view.forward.click()
    assert view.pages() == 3 and "Day 0" in view.accessibleName()
    view.forward.click()
    assert [point.label for point in view.forecast()] == ["Day 5", "Day 6"]
    view.back.click()
    assert view.page == 1
    updated = await show(window, "weather", **{**WEATHER, "period": "Tomorrow", "temperature": -8})
    assert updated is view and len(deck.cards) == 1
    assert view.page == 0 and "Tomorrow" in view.accessibleName()
    bad = await window._engine._handle_tool_call("show_card", {"type": "weather", "data": {}})
    assert "error" in json.loads(bad)
    assert view.data.temperature == -8
    assert "Assistant card" not in window.assistant_mode.home.captions.status
    view.dismiss.click()
    assert not deck.cards and not view.isVisible()
    reopened = await window._engine._handle_tool_call(
        "show_card", {"type": "weather", "action": "reopen", "data": WEATHER}
    )
    assert json.loads(reopened)["visible"]
    assert deck.cards["card:weather"] is view and view.data.temperature == -8


async def test_world_time_comes_from_qt_and_is_returned_to_the_model(window):
    response = await window._engine._handle_tool_call(
        "show_card",
        {"type": "world_clock", "data": {"location": "Tokyo", "timezone": "Asia/Tokyo"}},
    )
    clock = window.assistant_mode.home.carousel.cards["card:world_clock"]
    assert json.loads(response)["local_time"] in (
        clock.data.now().addSecs(-60).toString("yyyy-MM-dd HH:mm t"),
        clock.data.now().toString("yyyy-MM-dd HH:mm t"),
    )
    assert clock.data.now().offsetFromUtc() == 9 * 3600
    window.assistant_mode.snapshots.expire()
    assert "Tokyo" in clock.accessibleName()


async def test_row_details_empty_day_and_paging(window):
    agenda = await show(window, "agenda", title="Monday", items=[])
    assert "No events" in agenda.accessibleName() and not agenda.rows[0].isVisible()
    await show(window, "agenda", title="Tuesday", items=[MEETING])
    agenda.rows[0].click()
    assert agenda.expanded == 0 and "Conference room" in agenda.accessibleName()
    agenda.rows[0].click()
    assert agenda.expanded is None
    results = await show(window, "search", title="Travel", items=ITEMS + [MEETING])
    results.forward.click()
    assert results.page == 1 and results.rows[2].isHidden()
    results.rows[1].click()
    assert results.expanded == 4 and results.rows[0].accessibleName() == "Back to list"
    assert not results.grab().isNull()
    results.back.click()
    assert results.expanded is None and results.page == 0


async def test_shopping_list_with_empty_source_displays_and_keeps_ticks_on_update(window):
    items = [{"label": name} for name in ("Coffee", "Chocolate", "Bread", "Eggs")]
    view = await show(window, "checklist", title="Groceries", source="", items=items)
    assert view.pages() == 2
    view.rows[0].click()
    assert view.checked == {0}

    # A follow-up can fill in optional columns that the first call omitted.
    updated = await show(
        window,
        "checklist",
        title="Groceries",
        items=[{**item, "value": "", "detail": " "} for item in items] + [{"label": "Milk"}],
    )
    assert updated is view and updated.checked == {0}
    assert view.page == 1
    assert "Eggs" in view.rows[0].accessibleName()
    assert "Milk" in view.rows[1].accessibleName()


async def test_checklist_swipes_do_not_toggle_and_ticks_follow_reordering(window, qtbot):
    await show(window, "answer", **ANSWER)
    view = await show(window, "checklist", title="Groceries", items=ITEMS)
    deck = window.assistant_mode.home.carousel
    view.rows[1].click()
    assert view.checked == {1}
    button = view.rows[0]
    origin = button.rect().center()
    qtbot.mousePress(button, Qt.LeftButton, pos=origin)
    qtbot.mouseMove(button, pos=origin - QPoint(45, 0))
    qtbot.mouseRelease(button, Qt.LeftButton, pos=origin - QPoint(115, 0))
    assert deck.selected == "card:answer" and view.checked == {1}
    await show(window, "checklist", title="Groceries", items=list(reversed(ITEMS)))
    assert view.checked == {2} and view.rows[0].isHidden()
    deck.next.click()
    view.forward.click()
    view.rows[0].click()
    assert view.checked == {2, 3}
    await show(window, "checklist", title="New", items=ITEMS)
    assert not view.checked


async def test_hidden_and_private_cards_and_settings(window):
    home = window.assistant_mode.home
    calls = []
    window._engine.tool_started.connect(calls.append)
    await show(window, "agenda", title="Tomorrow", items=[MEETING])
    assert json.loads(calls[-1].arguments_json) == {"type": "agenda"}
    await show(window, "reminders", title="Today", items=[MEETING])
    await show(window, "home", title="Room", items=[dict(label="Light", value="On")])
    await show(window, "route", **ROUTE)
    home.clock.click()
    await show(window, "weather", **WEATHER)
    assert not home.carousel.isVisible() and not home.tasks.isVisible()
    window._engine._set_state(EngineState.IDLE)
    assert list(home.carousel.cards) == ["card:weather"]
    home.clock.click()
    assert home.carousel.isVisible()
    save_settings({"disabled_tools": '["show_card"]'})
    window.settings_saved.emit()
    assert not home.carousel.cards


async def test_expiry_runs_in_compact_mode_and_interactions_extend_only_that_card(
    window, monkeypatch
):
    now = 0
    monkeypatch.setattr(snapshots, "monotonic", lambda: now)
    owner = window.assistant_mode.snapshots
    deck = window.assistant_mode.home.carousel
    await show(window, "answer", **ANSWER)
    await show(window, "weather", **WEATHER)
    view = await show(window, "recipe", **RECIPE)
    now = 100
    view.forward.click()
    assert "Steep" in view.accessibleName()
    window.showNormal()
    assert owner._timer.isActive()
    now = 125
    owner.expire()
    assert set(deck.cards) == {"card:weather", "card:recipe"}
    now = 1801
    owner.expire()
    assert list(deck.cards) == ["card:recipe"]
    now = 1901
    owner.expire()
    assert not deck.cards and not owner._timer.isActive()


async def test_only_generated_images_open_a_gallery(window, monkeypatch):
    engine = window._engine
    engine._images = ImageStudio(MockImageProvider(), "openai")
    deck = window.assistant_mode.home.carousel
    await engine._handle_tool_call("generate_image", {"prompt": "A blue square"})
    view = deck.cards["card:gallery"]
    (first,) = view.data.images
    assert not view.grab().isNull()
    second = type(first)("second", first.data_url)
    engine.card_requested.emit(Gallery((first, second)))
    view.forward.click()
    preview = Mock()
    monkeypatch.setattr("roomkit_assistant.cards.gallery.view.show_image", preview)
    view.click()
    preview.assert_called_once_with(second, window)
    view.dismiss.click()
    engine.images_shown.emit((first,))
    assert not deck.cards
    engine._disabled_tools = frozenset({"show_card"})
    await engine._handle_tool_call("generate_image", {"prompt": "A tree"})
    assert not deck.cards
    await engine._close_image_studio()


async def test_follow_up_reveals_a_card_that_left_the_screen_unless_reviewing(window):
    deck = window.assistant_mode.home.carousel
    await show(window, "agenda", title="Monday", items=[])
    weather = await show(window, "weather", **WEATHER)
    await show(window, "answer", **ANSWER)
    current = await show(window, "recipe", **RECIPE)
    assert weather.isHidden()
    current.priority = True
    await show(window, "weather", **WEATHER)
    assert deck.selected == "card:recipe"
    current.priority = False
    await show(window, "weather", **WEATHER)
    assert deck.selected == "card:weather" and weather.isVisible()
