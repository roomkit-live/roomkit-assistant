"""A single music card follows the player independently of Live and Activity."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PySide6.QtCore import QBuffer, QIODevice, QPoint, Qt
from PySide6.QtGui import QImage

from roomkit_assistant import desktop_tools
from roomkit_assistant.cards.music import player as music_player
from roomkit_assistant.cards.music.model import MusicCard, parse_card
from roomkit_assistant.cards.music.view import _cover
from roomkit_assistant.cards.tools import SHOW_CARD_TOOL
from roomkit_assistant.conversation_tasks import ConversationTask
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.settings import save_settings
from roomkit_assistant.toolset import SESSION_TOOLS, ToolSet
from roomkit_assistant.widgets.main_window import MainWindow

TRACK = MusicCard(title="So What", artist="Miles Davis", source="Radio", playing=True)


@pytest.fixture
def window(qtbot, monkeypatch):
    monkeypatch.setattr(music_player, "can_follow", lambda _: False)
    monkeypatch.setattr(desktop_tools, "serves", lambda name: name == "media_control")
    monkeypatch.setattr(music_player, "control", AsyncMock())
    monkeypatch.setattr(music_player, "snapshot", AsyncMock(return_value=None))
    widget = MainWindow()
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)
    widget._header.assistant.click()
    widget._engine._set_state(EngineState.ACTIVE)
    yield widget
    widget._engine._set_state(EngineState.IDLE)
    widget.assistant_mode.music.hide()


async def test_music_ignores_other_card_fields_on_playback_and_redisplay(window):
    engine = window._engine
    deck = window.assistant_mode.home.carousel
    track = dict(
        title="Fix You",
        artist="Coldplay",
        album="X&Y",
        source="Radio",
        playing=True,
        position=52,
        duration=295,
    )
    data = {**track, "artwork": None, "value": "0:52 / 4:55", "detail": "", "items": []}
    for attempt in ({"type": "music"}, {"type": "music", "action": "show", "labels": []}):
        result = await engine._handle_tool_call("show_card", {**attempt, "data": data})
        assert json.loads(result)["id"] == MusicCard.id
        assert list(deck.cards) == [MusicCard.id]
        assert deck.cards[MusicCard.id].track == MusicCard(**track)
        deck.cards[MusicCard.id].action.click()
    assert data["items"] == [] and data["artwork"] is None
    assert "music:" in SHOW_CARD_TOOL["parameters"]["properties"]["data"]["description"]
    music_player.control.assert_not_called()


@pytest.mark.parametrize("data", [None, {"duration": None, "position": "", "playing": None}])
async def test_missing_optional_music_metadata_requests_the_local_player(
    window, monkeypatch, data
):
    monkeypatch.setattr(music_player, "can_follow", lambda _: True)
    music_player.snapshot.return_value = TRACK
    result = await window._engine._handle_tool_call("show_card", {"type": "music", "data": data})
    assert json.loads(result)["id"] == MusicCard.id
    await window.assistant_mode.music._read
    assert window.assistant_mode.music.track == TRACK
    music_player.control.assert_not_called()


@pytest.mark.parametrize("invalid", [{"command": "play"}, ["bad"], {"artist": 1}])
async def test_unsupported_music_data_allows_one_display_only_correction(window, invalid):
    engine = window._engine
    data = {"title": "Private", **invalid} if isinstance(invalid, dict) else invalid
    args = {"type": "music", "data": data}
    result = json.loads(await engine._handle_tool_call("show_card", args))
    assert result["retryable"] and "playback" in result["instruction"]
    assert "Private" not in str(result)
    assert not json.loads(await engine._handle_tool_call("show_card", args))["retryable"]
    assert not window.assistant_mode.home.carousel.cards
    result = await engine._handle_tool_call(
        "show_card", {"type": "music", "data": {"title": "One"}}
    )
    assert json.loads(result)["id"] == MusicCard.id
    music_player.control.assert_not_called()


async def test_showing_a_music_card_does_not_report_or_start_playback(window):
    args = {"type": "music", "data": {"artist": "Coldplay", "playing": True}}
    result = json.loads(await window._engine._handle_tool_call("show_card", args))
    assert result["id"] == MusicCard.id
    assert result["playback_changed"] is False
    assert "display only" in result["instruction"].lower()
    assert "playing" not in result
    music_player.control.assert_not_awaited()


async def test_reopen_music_before_first_show_and_after_swiping(window):
    engine = window._engine
    deck = window.assistant_mode.home.carousel

    async def command(action):
        result = await engine._handle_tool_call("show_card", {"type": "music", "action": action})
        return json.loads(result)

    assert (await command("status"))["display"] == "missing"
    assert not deck.cards
    result = await command("reopen")
    assert result["display"] == "center" and result["playback_changed"] is False
    player = deck.cards[MusicCard.id]
    engine.card_requested.emit(TRACK)
    await engine._handle_tool_call(
        "show_card", {"type": "answer", "data": {"title": "15% of $80", "value": "$12"}}
    )
    assert (await command("status"))["display"] == "side"
    assert deck.selected == "card:answer"
    assert (await command("reopen"))["display"] == "center"
    assert deck.cards[MusicCard.id] is player and player.track == TRACK
    window.assistant_mode.home.clock.click()
    hidden = await command("reopen")
    assert hidden["display"] == "hidden" and "clock" in hidden["hint"]
    assert not player.isVisible()
    window.assistant_mode.home.clock.click()
    player.action.click()
    assert (await command("status"))["display"] == "dismissed"
    assert (await command("reopen"))["visible"]
    assert deck.selected == MusicCard.id
    music_player.control.assert_not_awaited()


@pytest.fixture
def playback(window, monkeypatch):
    engine = window._engine
    mcp = [
        {"name": "play", "parameters": {"properties": {"device_id": {"type": "string"}}}},
        {"name": "get_devices", "parameters": {}},
    ]
    tools = ToolSet([SHOW_CARD_TOOL], [], mcp, servers={"play": "Radio", "get_devices": "Radio"})
    engine._toolset = tools
    dispatch = AsyncMock(return_value='{"result":"Playback started/resumed."}')
    manager = SimpleNamespace(get_app_tool_info=lambda _: None, handle_tool_call=dispatch)
    monkeypatch.setattr(engine._clients, "mcp", manager)
    return dispatch


async def test_mcp_play_displays_the_player_once_without_replaying(window, playback):
    engine = window._engine
    deck = window.assistant_mode.home.carousel
    await engine._handle_tool_call("get_devices", {})
    assert not deck.cards
    playback.reset_mock()
    await engine._handle_tool_call("play", {"device_id": "one"})
    assert deck.selected == MusicCard.id
    assert deck.cards[MusicCard.id].track == MusicCard(source="Radio")
    await engine._handle_tool_call("show_card", {"type": "music", "action": "reopen"})
    playback.assert_awaited_once_with("play", {"device_id": "one"})
    music_player.control.assert_not_awaited()


@pytest.mark.parametrize("case", ["error", "different_server", "disabled", "other_room"])
async def test_mcp_play_skips_unrelated_or_failed_requests(window, playback, monkeypatch, case):
    engine = window._engine
    if case == "error":
        playback.return_value = '{"error":"No device"}'
    elif case == "different_server":
        engine._toolset.servers["get_devices"] = "Other"
    elif case == "disabled":
        engine._disabled_tools = frozenset({"show_card"})
    else:
        monkeypatch.setattr("roomkit.tools.context.current_tool_room_id", lambda: "unrelated")
    await engine._handle_tool_call("play", {})
    assert not window.assistant_mode.home.carousel.cards


async def test_model_card_survives_live_and_stays_separate_from_tasks(window, qtbot, monkeypatch):
    engine = window._engine
    home = window.assistant_mode.home
    deck = home.carousel
    engine.conversation_tasks.updated.emit(ConversationTask("task", "room", "Trip", "Plan"))
    opened = []
    window.assistant_mode.tasks.details.connect(opened.append)
    result = await engine._handle_tool_call(
        "show_card",
        {"type": "music", "id": "now_playing", "data": {"title": "One", "source": "Radio"}},
    )
    assert json.loads(result)["id"] == "now_playing"
    assert deck.selected == MusicCard.id and window.assistant_mode.tasks.counts() == (1, 0)
    music = deck.cards[MusicCard.id]
    assert music.track.title == "One" and music.next.isVisible()
    assert not window.assistant_mode.music._read
    deck.next.click()
    assert deck.selected == "task" and music.next.isHidden()
    await engine._handle_tool_call("show_card", {"type": "music", "data": {"title": "Two"}})
    assert deck.cards[MusicCard.id] is music and music.track.title == "Two"
    assert deck.selected == "task" and not opened
    qtbot.mouseClick(music, Qt.LeftButton)
    assert deck.selected == MusicCard.id and not opened
    engine._set_state(EngineState.IDLE)
    monkeypatch.setattr("roomkit_assistant.cards.task.controller.monotonic", lambda: 1e12)
    window.assistant_mode.tasks.expire()
    assert music.isVisible() and home.captions.isHidden()
    home.clock.click()
    assert not music.isVisible() and not window.assistant_mode.music._timer.isActive()
    assert home.tasks.text() == "1 task running"
    home.clock.click()
    assert music.isVisible()
    music.action.click()
    assert list(deck.cards) == ["task"]
    music_player.control.assert_not_called()
    engine.media_key_sent.emit("next")
    assert list(deck.cards) == ["task"]
    engine.card_requested.emit(TRACK)
    assert deck.selected == MusicCard.id


async def test_player_updates_and_direct_controls_become_independent_of_live(window, monkeypatch):
    monkeypatch.setattr(music_player, "can_follow", lambda _: True)
    snapshot = music_player.snapshot
    snapshot.side_effect = [
        MusicCard(source="Spotify", title="One", playing=True, duration=300, position=40),
        MusicCard(source="Spotify", title="Two", playing=False),
        MusicCard(source="Spotify", title="Three", playing=True),
    ]
    engine = window._engine
    await engine._handle_tool_call("show_card", {"type": "music"})
    home = window.assistant_mode.home
    music = home.carousel.cards[MusicCard.id]
    await window.assistant_mode.music._read
    assert music.track.title == "One" and 40 <= music.position() < 42
    assert music.play_pause.accessibleName() == "Pause"
    engine._set_state(EngineState.IDLE)
    window.assistant_mode.music._next_read = 0
    window.assistant_mode.music._tick()
    await window.assistant_mode.music._read
    assert music.track.title == "Two" and music.play_pause.accessibleName() == "Play"
    music.next.click()
    music.next.click()
    await window.assistant_mode.music._command
    await asyncio.sleep(0)
    music_player.control.assert_awaited_once_with("next", "Spotify")
    assert music.track.title == "Three"
    home.chat.click()
    assert not window.assistant_mode.music._timer.isActive()


async def test_cancelling_reads_keeps_late_metadata_out_of_new_card(window, monkeypatch):
    monkeypatch.setattr(music_player, "can_follow", lambda source: not source)

    async def late(_source):
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            return MusicCard(title="Old track")

    monkeypatch.setattr(music_player, "snapshot", late)
    window._engine.card_requested.emit(MusicCard())
    button = window.assistant_mode.home.carousel.cards[MusicCard.id]
    await asyncio.sleep(0)
    stale = window.assistant_mode.music._read
    window._engine.card_requested.emit(TRACK)
    await stale
    assert button.track == TRACK


async def test_system_keys_from_voice_and_buttons_reuse_one_slot(window, monkeypatch):
    engine = window._engine
    deck = window.assistant_mode.home.carousel
    send = AsyncMock(return_value='{"error":"No player"}')
    monkeypatch.setattr(desktop_tools, "call_desktop_tool", send)
    await engine._handle_tool_call("media_control", {"action": "play_pause"})
    assert not deck.cards
    send.return_value = '{"action":"play_pause"}'
    await engine._handle_tool_call("media_control", {"action": "play_pause"})
    assert list(deck.cards) == [MusicCard.id]
    button = deck.cards[MusicCard.id]
    assert button.track == MusicCard() and button.play_pause.accessibleName() == "Play or pause"
    engine.card_requested.emit(TRACK)
    button.previous.click()
    await window.assistant_mode.music._command
    music_player.control.assert_awaited_once_with("previous", "")
    assert not button.track.title and button.track.playing is None
    music_player.control.side_effect = OSError()
    button.next.click()
    await window.assistant_mode.music._command
    assert "Control unavailable" in button.accessibleName()
    assert button.next.isEnabled()


async def test_swiping_from_playback_control_only_changes_card(window, qtbot):
    engine = window._engine
    engine.card_requested.emit(TRACK)
    engine.conversation_tasks.updated.emit(ConversationTask("task", "room", "Trip", "Plan"))
    deck = window.assistant_mode.home.carousel
    button = deck.cards[MusicCard.id].play_pause
    origin = button.rect().center()
    qtbot.mousePress(button, Qt.LeftButton, pos=origin)
    qtbot.mouseMove(button, pos=origin - QPoint(40, 0))
    qtbot.mouseRelease(button, Qt.LeftButton, pos=origin - QPoint(110, 0))
    assert deck.selected == "task" and button.isHidden()
    music_player.control.assert_not_called()


async def test_disabled_cards_and_media_keys_and_unrelated_rooms(window, monkeypatch):
    engine = window._engine
    deck = window.assistant_mode.home.carousel
    assert "show_card" in SESSION_TOOLS
    monkeypatch.setattr("roomkit.tools.context.current_tool_room_id", lambda: "unrelated")
    assert "error" in await engine._handle_tool_call("show_card", {"type": "music"})
    monkeypatch.setattr("roomkit.tools.context.current_tool_room_id", lambda: engine._room_id)
    engine._disabled_tools = frozenset({"show_card"})
    assert "error" in await engine._handle_tool_call("show_card", {"type": "music"})
    assert not deck.cards
    engine._disabled_tools = frozenset({"media_control"})
    await engine._handle_tool_call("show_card", {"type": "music"})
    assert deck.cards[MusicCard.id].play_pause.isHidden()
    save_settings({"disabled_tools": '["show_card"]'})
    window.settings_saved.emit()
    assert not deck.cards


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "weather"},
        {"type": "music", "id": "some-task"},
        {"type": "music", "data": {"command": "something"}},
        {"type": "music", "data": {"position": -1}},
        {"type": "music", "data": {"duration": float("nan")}},
        {"type": "music", "data": {"playing": "yes"}},
        {"type": "music", "data": {"artist": 40}},
    ],
)
def test_only_known_card_data_is_accepted(bad):
    with pytest.raises(ValueError):
        parse_card(bad)


def test_local_players_normalize_time_and_only_accept_named_controls(monkeypatch):
    responses = iter(
        [
            '{"source":"Spotify","title":"One","duration":562000,"position":154}',
            '{"source":"Apple Music","title":"Two","duration":90,"position":23}',
            "true",
        ]
    )
    calls = []

    def read(language, script, *args):
        calls.append(args)
        return next(responses)

    monkeypatch.setattr(music_player, "_script", read)
    assert music_player._mac_player("").duration == 562
    assert music_player._mac_player("Music").duration == 90
    music_player._mac_player("spotify", "play_pause")
    with pytest.raises(ValueError):
        music_player._mac_player("spotify", "custom")
    assert calls == [("", ""), ("Apple Music", ""), ("Spotify", "play_pause")]


def test_artwork_is_limited_to_known_services_and_bounded_raster_images(qapp):
    assert music_player.cover_url("https://i.scdn.co/image/cover")
    assert music_player.cover_url("https://is1-ssl.mzstatic.com/image/cover")
    assert not music_player.cover_url("file:///tmp/cover.png")
    assert not music_player.cover_url("https://i.scdn.co@localhost/cover")
    assert not music_player.cover_url("https://i.scdn.co.invalid/cover")
    assert _cover(b"<svg></svg>").isNull()
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    art = QImage(20, 20, QImage.Format_RGB32)
    art.fill(Qt.red)
    assert art.save(buffer, "PNG")
    assert _cover(buffer.data().data()).pixelColor(5, 5) == Qt.red
