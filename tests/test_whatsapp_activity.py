"""Timing signals never compete with a reaction chosen by the assistant."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from roomkit.models import ProviderResult

from roomkit_assistant import whatsapp_activity as activity


@pytest.fixture
def turn(monkeypatch):
    assert activity._EYES_SECONDS == 5
    monkeypatch.setattr(activity, "_EYES_SECONDS", 0.015)
    source = SimpleNamespace(
        send_typing=AsyncMock(return_value="sent"),
        react_to_self=AsyncMock(
            return_value=ProviderResult(success=True, provider_message_id="sent")
        ),
    )
    return activity.Activity(source, "+15550002222", "private-id", lambda: True)


async def wait_for_eyes(turn):
    async with asyncio.timeout(2):
        while not turn.source.react_to_self.await_count:
            await asyncio.sleep(0.005)


async def test_short_turn_and_slow_delivery_never_add_eyes(turn):
    async with turn.show() as pause_typing:
        await pause_typing()
        await asyncio.sleep(0.04)
    turn.source.react_to_self.assert_not_awaited()
    assert turn.source.send_typing.await_args_list == [
        call(turn.recipient, is_typing=True),
        call(turn.recipient, is_typing=False),
    ]


async def test_slow_turn_clears_temporary_eyes_and_logs_only_local_status(turn, caplog):
    with caplog.at_level(logging.INFO, logger=activity.__name__):
        async with turn.show() as pause_typing:
            await wait_for_eyes(turn)
            await pause_typing()
            turn.source.send_typing.assert_awaited_with(turn.recipient, is_typing=False)
            turn.source.react_to_self.assert_awaited_once_with("private-id", "👀")
            assert "state=composing result=sent" in caplog.text
            assert "state=paused result=sent" in caplog.text
    assert turn.source.react_to_self.await_args_list == [
        call("private-id", "👀"),
        call("private-id", ""),
    ]
    assert "start=sent" in caplog.text and "pause=sent" in caplog.text
    assert "temporary_reaction=removed" in caplog.text
    assert "private-id" not in caplog.text and turn.recipient not in caplog.text


@pytest.mark.parametrize("emoji", ["👀", "❤️", "👍"])
@pytest.mark.parametrize("late", [False, True])
async def test_deliberate_reaction_is_never_undone(turn, emoji, late):
    async with turn.show():
        if late:
            await wait_for_eyes(turn)
        await turn.choose(emoji)
        await asyncio.sleep(0.035)
    expected = [call("private-id", "👀")] if late and emoji != "👀" else []
    assert turn.source.react_to_self.await_args_list == [*expected, call("private-id", emoji)]


@pytest.mark.parametrize("error", ["whatsapp_rejected", "whatsapp_unconfirmed"])
async def test_failed_replacement_clears_only_known_temporary_reaction(turn, error):
    async with turn.show():
        await wait_for_eyes(turn)
        turn.source.react_to_self.return_value = ProviderResult(success=False, error=error)
        await turn.choose("❤️")
    expected = ["👀", "❤️"]
    if error == "whatsapp_rejected":
        expected.append("")
    assert [args.args[1] for args in turn.source.react_to_self.await_args_list] == expected


async def test_stop_during_generation_removes_temporary_reaction(turn):
    async def run():
        async with turn.show():
            await asyncio.Event().wait()

    work = asyncio.create_task(run())
    await wait_for_eyes(turn)
    work.cancel()
    with pytest.raises(asyncio.CancelledError):
        await work
    turn.source.react_to_self.assert_awaited_with("private-id", "")
    turn.source.send_typing.assert_awaited_with(turn.recipient, is_typing=False)


@pytest.mark.parametrize("reason", ["selection", "revoked"])
async def test_no_automatic_reaction_for_selection_or_revoked_access(turn, reason):
    if reason == "selection":
        turn.note_id = None
    else:
        turn.allowed = lambda: False
    async with turn.show():
        await asyncio.sleep(0.04)
    turn.source.react_to_self.assert_not_awaited()


async def test_typing_errors_are_private_and_independent_of_the_timer(turn, caplog):
    turn.source.send_typing.side_effect = [RuntimeError("sensitive details"), "private-id"]
    with caplog.at_level(logging.INFO, logger=activity.__name__):
        async with turn.show():
            await wait_for_eyes(turn)
    assert "start=failed" in caplog.text and "pause=unknown" in caplog.text
    assert "sensitive details" not in caplog.text and "private-id" not in caplog.text


async def test_read_receipt_is_best_effort_and_keeps_the_message_out_of_logs(monkeypatch, caplog):
    message = SimpleNamespace(provider_message_id="private-id")
    await activity.mark_read(SimpleNamespace(), message)
    source = SimpleNamespace(mark_read=AsyncMock(return_value="sent"))
    with caplog.at_level(logging.INFO, logger=activity.__name__):
        await activity.mark_read(source, message)
        source.mark_read.assert_awaited_once_with(message)
        assert not caplog.text
        source.mark_read.side_effect = RuntimeError("private-id")
        await activity.mark_read(source, message)
        source.mark_read = AsyncMock(return_value="unavailable")
        await activity.mark_read(source, message)
    assert caplog.text.count("read receipt not sent") == 2
    assert "private-id" not in caplog.text
