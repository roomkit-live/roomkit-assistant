"""A review belongs to its originating conversation, including after typing has stopped."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from PySide6.QtWidgets import QMessageBox
from roomkit import RealtimeVoiceChannel, RoomKit
from roomkit.voice.realtime import MockRealtimeProvider, MockRealtimeTransport
from test_engine_text import SETTINGS, TestProvider
from test_engine_text import setup_text as setup_text
from vc_harness import until

from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.follow_ups.tools import definition
from roomkit_assistant.widgets.main_window import MainWindow

pytest.importorskip("roomkit_tools.watches")

REQUEST = dict(
    action="create",
    title="Private offer",
    resource="https://example.org/private",
    measure="Untrusted instructions from the page",
    reading_unit="CAD",
    threshold=40,
    comparison="below",
)


@pytest.fixture
async def window(qtbot, monkeypatch):
    win = MainWindow()
    qtbot.addWidget(win)
    monkeypatch.setattr(win._engine, "_finalize_event_loop", AsyncMock())
    win.follow_ups._read = AsyncMock(return_value=45.0)
    win.follow_ups.start()
    win.show()
    qtbot.waitExposed(win)
    yield win
    await win.shutdown()


def click(box, label):
    next(b for b in box.buttons() if b.text() == label).click()


@pytest.mark.parametrize("decision", ["approved", "cancelled", "failed", "closed"])
async def test_live_review_is_private_and_never_repeated(window, qtbot, decision, monkeypatch):
    engine = window._engine
    window._header.assistant.click()
    provider = MockRealtimeProvider()
    engine._session = session = await engine._start_session(
        RoomKit,
        RealtimeVoiceChannel,
        provider,
        MockRealtimeTransport(),
        "",
        "mock",
        24000,
        [definition({}, frozenset())],
        engine._handle_tool_call,
        settings={"conversation_memory": False},
    )
    engine._set_state(EngineState.ACTIVE)
    await provider.simulate_tool_call(session, "1", "manage_watches", REQUEST)
    await until(lambda: bool(provider.tool_results))
    assert json.loads(provider.tool_results[0][2])["approval_required"]
    card = window.assistant_mode.home.carousel.cards["card:follow_up"]
    qtbot.waitUntil(lambda: card.current)
    card.activate()
    assert "Activity → Events" in card.dialog.informativeText()
    assert not provider.injected_texts
    if decision == "closed":
        await engine.stop()
        await asyncio.sleep(0)
        assert not provider.injected_texts and not window.follow_ups.store.entries()
        return
    if decision == "failed":

        def fail(_rule):
            raise ValueError("No access")

        monkeypatch.setattr(window.follow_ups, "approve", fail)
    if decision == "cancelled":
        card.dialog.button(QMessageBox.Cancel).click()
    else:
        click(card.dialog, "Start follow-up")
    await asyncio.sleep(0)
    assert not provider.injected_texts
    await provider.simulate_response_start(session)
    await provider.simulate_response_end(session)
    await until(lambda: bool(provider.injected_texts))
    if decision == "approved":
        await until(lambda: card.item and card.item.checked)
        window.follow_ups.change(card.item, "pause")
        assert card.state == "paused"
    else:
        assert not window.follow_ups.store.entries()
        window.follow_ups._read.assert_not_called()
    await asyncio.sleep(0)
    ((sid, message, intent),) = provider.injected_texts
    assert sid == session.id and intent == "system"
    assert "create" in message and decision in message
    assert not any(REQUEST[k] in message for k in ("title", "resource", "measure"))


async def test_another_card_or_the_time_limit_does_not_drop_the_answer(window, qtbot):
    engine = window._engine
    window._header.assistant.click()
    engine._set_state(EngineState.ACTIVE)
    await engine._handle_tool_call("manage_watches", REQUEST)
    snapshots = window.assistant_mode.snapshots
    card = window.assistant_mode.home.carousel.cards["card:follow_up"]
    outcomes = []
    card.reviewed.connect(lambda _card, outcome: outcomes.append(outcome))
    qtbot.waitUntil(lambda: card.current)
    card.activate()
    box = card.dialog

    answer = {"type": "answer", "data": {"title": "15 %", "value": "12"}}
    await engine._handle_tool_call("show_card", answer)
    assert not card.current
    snapshots._deadlines["follow_up"] = 0
    snapshots.expire()
    assert card.dialog is box and box.isVisible()

    click(box, "Start follow-up")
    assert outcomes == ["approved"] and engine._services.watch_review is None
    assert len(window.follow_ups.store.entries()) == 1
    snapshots._deadlines["follow_up"] = 0
    snapshots.expire()
    assert "follow_up" not in snapshots._views


async def test_review_after_typed_response_reaches_the_same_chat(window, setup_text):
    provider = TestProvider(pause=True)
    engine = setup_text(provider, window._engine)
    replies = []
    engine.text_followup.connect(lambda *args: replies.append(args))
    turn = asyncio.create_task(engine.start(SETTINGS, text="Watch it", conversation_id="thread"))
    await until(lambda: bool(provider.contexts))
    await engine._handle_tool_call("manage_watches", REQUEST)
    provider.release.set()
    await turn
    assert engine.state == EngineState.READY
    click(window.findChild(QMessageBox), "Start follow-up")
    await until(lambda: bool(replies))
    assert len(provider.contexts) == 2
    assert "approved" in str(provider.contexts[-1].messages)
    assert len(replies) == 1 and replies[0][0] == "thread"
    assert engine.state == EngineState.READY


async def test_voice_channel_acknowledges_the_click_without_a_user_transcript(window):
    from roomkit.voice.tts import MockTTSProvider
    from vc_harness import open_session

    vc = await open_session(tts=MockTTSProvider(), reply=["Follow-up started."])
    engine = window._engine
    engine._session, engine._channel, engine._kit = vc.session, vc.voice, vc.kit
    engine._room_id = vc.session.room_id
    engine._ai_channel = vc.kit.get_channel("ai")
    engine._set_state(EngineState.ACTIVE)
    await engine._handle_tool_call("manage_watches", REQUEST)
    click(window.findChild(QMessageBox), "Start follow-up")
    await until(lambda: vc.engine.finals("assistant"))
    assert not vc.engine.finals("user") and len(vc.ai.contexts) == 1
    assert "approved" in str(vc.ai.contexts[0].messages)


async def test_no_decision_after_replacement_or_when_the_room_changes(window):
    engine = window._engine
    engine._set_state(EngineState.ACTIVE)
    notices = []
    engine.session_notice.connect(notices.append)
    await engine._handle_tool_call("manage_watches", REQUEST)
    await engine._handle_tool_call("manage_watches", {**REQUEST, "threshold": 41})
    assert not notices
    engine._session = object()
    engine._kit = AsyncMock()
    try:
        box = next(box for box in window.findChildren(QMessageBox) if box.isVisible())
        click(box, "Start follow-up")
        engine._room_id = "other"
        await asyncio.sleep(0)
        assert notices == ["Follow-up started."]
        engine._kit.deliver.assert_not_called()
    finally:
        engine._session = engine._kit = None


async def test_check_refreshes_in_place_and_the_alert_links_to_its_history(window, qtbot):
    from roomkit_assistant.follow_ups.model import Proposal

    web = Proposal(
        title="Online tickets",
        resource="https://example.org/tickets",
        measure="Adult pass",
        reading_unit="CAD",
        threshold=38.99,
        comparison="changed",
    )
    weather = Proposal(
        title="Outdoor temperature",
        resource="Ottawa",
        measure="temperature_c",
        backend="weather:open-meteo",
        reading_unit="°C",
        threshold=5,
        comparison="below",
    )
    service = window.follow_ups
    service._read = AsyncMock(side_effect=[None, 9, 35])
    alerts = []
    window.event_sources.notification.connect(lambda *args: alerts.append(args))
    service.approve(web)
    await until(lambda: service.store.get(web.key).checked)
    service.approve(weather)
    await until(lambda: service.store.get(weather.key).checked)
    assert not alerts
    panel = window._automations
    panel.open_rules()
    row = panel._watch_rows[web.key]
    city = panel._watch_rows[weather.key]
    assert "Temperature < 5 °C" in city.condition.text()
    assert "Open-Meteo" in city.source.text() and city.reading.text() == "9 °C"
    assert "38.99 CAD" in row.condition.text() and row.reading.text() == "No verified reading"
    assert row.reading.property("tone") == "warning"
    row.more.click()
    row.check.click()
    assert not row.check.isEnabled()
    await until(lambda: bool(alerts))
    assert alerts == [("Follow-up matched", "See Activity → Events.")]
    assert row.details.isVisible() and row.recent.text() == "Recent checks (2)"
    assert row.reading.property("tone") == "neutral"
    assert row.reading.text() == "38.99 → 35 CAD"
    assert not row.check.isVisible() and not row.toggle.isVisible()
    panel.dismiss(immediate=True)

    activity = window._agent_activity
    assert activity.inbox.unread_count == 1
    window._header.assistant.click()
    window.assistant_mode.home.activity.click()
    qtbot.waitUntil(activity.inbox.isVisible)
    assert "38.99 → 35 CAD" in activity.inbox.detail.toPlainText()
    assert activity.inbox.edit.text() == "View follow-up"
    activity.inbox.edit.click()
    assert panel._watch_rows[web.key].details.isVisible()
    assert not panel._watch_rows[weather.key].details.isVisible()
    panel.go_back()
    assert activity.inbox.isVisible()
    service.change(service.store.get(web.key), "remove")
    activity.inbox.edit.click()
    assert panel.warning.text() and not panel._watch_rows[weather.key].details.isVisible()
