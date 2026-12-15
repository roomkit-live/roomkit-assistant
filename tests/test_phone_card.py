"""Only the approved phone call can own the controls on the assistant home."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import roomkit_tools
from PySide6.QtCore import QPoint, Qt
from vc_harness import until

from roomkit_assistant.cards.music.model import MusicCard
from roomkit_assistant.cards.phone import model
from roomkit_assistant.cards.phone.model import PhoneCard
from roomkit_assistant.cards.phone.session import CallSession
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.widgets.main_window import MainWindow


@pytest.fixture
def call(qtbot):
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window._header.assistant.click()
    engine = window._engine
    engine._room_id = "owner-room"
    engine._set_state(EngineState.ACTIVE)
    owner = roomkit_tools.TelephonyScope(engine._room_id, "assistant", "approved")
    hangup = AsyncMock(return_value=dict(call_id="first", status="ending", reply=None))
    phone = engine._clients.phone = SimpleNamespace(
        engine=engine,
        room=engine._room_id,
        allowed=Mock(return_value=True),
        backend=SimpleNamespace(hangup=hangup),
    )
    phone.cards = CallSession(phone)
    yield window, phone, owner
    engine._clients.phone = None
    engine._set_state(EngineState.IDLE)


async def test_pickup_and_report_stay_on_one_card_while_swiping(call, qtbot, monkeypatch):
    window, phone, owner = call
    mode = window.assistant_mode
    deck = mode.home.carousel
    phone.engine.card_requested.emit(MusicCard(title="Track", source="Radio"))
    phone.cards.approve(owner, "Alex", "sip")
    assert "card:phone" not in deck.cards
    phone.cards.accepted("first")
    card = deck.cards["card:phone"]
    assert card.current and card.action.text() == "Cancel" and card.dismiss.isHidden()
    assert card.data.elapsed() == ""
    assert not card.grab().isNull()
    button = card.action
    start = button.rect().center()
    end = start + QPoint(118, 0)
    qtbot.mousePress(button, Qt.LeftButton, pos=start)
    qtbot.mouseMove(button, end)
    qtbot.mouseRelease(button, Qt.LeftButton, pos=end)
    await asyncio.sleep(0)
    assert deck.selected == MusicCard.id
    phone.backend.hangup.assert_not_called()
    monkeypatch.setattr(model, "monotonic", lambda: 254.0)
    phone.cards.answered(owner, "first", 100)
    mode.phone.tick()
    assert deck.selected == MusicCard.id and card.data.elapsed() == "02:34"
    deck.move_by(1)
    assert card.current and card.action.text() == "Hang up"
    assert deck.cards["card:phone"] is card
    card.action.click()
    card.action.click()
    await until(lambda: phone.backend.hangup.await_count == 1)
    assert card.data.status == "ending"
    assert card.action.isHidden() and card.dismiss.isHidden()
    args, kwargs = phone.backend.hangup.await_args
    assert kwargs == {"call_id": "first"}
    assert args[0].room_id == owner.room_id and args[0].caller_id == owner.caller_id
    assert args[0].request_id != owner.request_id
    reply = "<b>Tomorrow</b> at two." * 18
    phone.cards.finished(
        owner, dict(call_id="first", status="completed", duration_seconds=192, reply=reply)
    )
    assert card.data.elapsed() == "03:12" and card.action.text() == "View report"
    assert card.dismiss.isVisible() and phone.engine.state == EngineState.ACTIVE
    card.action.click()
    assert card.report.isVisible() and card.report.toPlainText() == reply
    assert card.action.text() == "Back"
    card.action.click()
    assert card.report.isHidden()
    card.dismiss.click()
    assert "card:phone" not in deck.cards
    phone.backend.hangup.assert_awaited_once()


async def test_explicit_cancel_is_bound_to_the_original_call(call):
    window, phone, owner = call
    deck = window.assistant_mode.home.carousel
    phone.cards.approve(owner, "+12025550123", "whatsapp")
    phone.cards.accepted("first")
    card = deck.cards["card:phone"]
    old = card.data
    assert card.data.contact == "Phone call"
    card.action.click()
    await until(lambda: phone.backend.hangup.await_count == 1)
    phone.cards.finished(owner, dict(call_id="first", status="cancelled"))
    assert card.data.state == "Cancelled" and card.action.isHidden()
    next_owner = roomkit_tools.TelephonyScope(owner.room_id, owner.caller_id, "another")
    phone.cards.approve(next_owner, "Robin", "sip")
    phone.cards.accepted("second")
    await phone.cards.hang_up(old)
    phone.cards.finished(owner, dict(call_id="first", status="failed"))
    phone.engine.card_requested.emit(old)
    assert card.data.contact == "Robin" and card.data.status == "accepted"
    phone.backend.hangup.assert_awaited_once()
    phone.engine._set_state(EngineState.IDLE)
    assert "card:phone" not in deck.cards


async def test_controls_require_a_current_owner_and_permission(call):
    window, phone, owner = call
    deck = window.assistant_mode.home.carousel
    phone.engine.card_requested.emit(PhoneCard("Fake", "SIP", can_stop=True))
    assert not deck.cards
    phone.engine._disabled_tools = frozenset({"show_card"})
    phone.cards.approve(owner, "Alex", "sip")
    phone.cards.accepted("first")
    assert not deck.cards
    phone.engine._disabled_tools = frozenset()
    phone.allowed.return_value = False
    phone.cards.answered(owner, "first", 10)
    card = deck.cards["card:phone"]
    assert card.action.isHidden()
    await phone.cards.hang_up(card.data)
    phone.backend.hangup.assert_not_called()
    phone.engine._room_id = "other"
    phone.engine._set_state(EngineState.ACTIVE)
    assert not deck.cards
    phone.cards.finished(owner, dict(call_id="first", status="completed", reply="Private"))
    assert not deck.cards


async def test_hangup_failure_allows_retry_and_unconfirmed_end_is_visible(call):
    window, phone, owner = call
    phone.cards.approve(owner, "Alex", "whatsapp")
    phone.cards.accepted("first")
    card = window.assistant_mode.home.carousel.cards["card:phone"]
    phone.backend.hangup.side_effect = RuntimeError("Private provider error")
    card.action.click()
    await until(lambda: bool(card.data.warning))
    assert card.action.isEnabled() and "Private" not in card.data.warning
    phone.cards.finished(
        owner, dict(call_id="first", status="completed", hangup_warning="Check the remote line.")
    )
    assert card.data.state == "Hang-up unconfirmed"
    card.action.click()
    assert card.report.toPlainText() == "Check the remote line."
