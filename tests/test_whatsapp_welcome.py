"""Only synthetic WhatsApp accounts. No model or network calls."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
import test_whatsapp_guests
from roomkit.models import ProviderResult
from roomkit.sources import SourceStatus
from test_whatsapp_access import LID, OTHER, OWNER, message, verified
from test_whatsapp_accounts import configure, open_page
from test_whatsapp_chat import until
from test_whatsapp_guests import FIRST, SECOND, A, B, text
from test_whatsapp_owner_chat import MediaSource, opt_in

from roomkit_assistant import whatsapp_access as access
from roomkit_assistant import whatsapp_chat as chat
from roomkit_assistant import whatsapp_guests as guests
from roomkit_assistant import whatsapp_replies
from roomkit_assistant import whatsapp_welcome as welcome
from roomkit_assistant.settings import save_settings
from roomkit_assistant.whatsapp_accounts import Slot

linked = test_whatsapp_guests.linked


@pytest.mark.parametrize("slot", list(Slot))
async def test_new_owner_and_manual_guest_get_separate_introductions(
    qtbot, linked, monkeypatch, slot
):
    role, _ = configure(linked, slot)
    service = chat.chat_service()
    listener = service.for_slot(slot)
    model = Mock(side_effect=AssertionError("Do not ask a model to send welcomes"))
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", model)
    save_settings({"stt_language": "en"})
    service.start()
    try:
        await until(lambda: listener.connected)
        bot = slot.device()
        page = open_page(qtbot)
        comm = page.communications
        comm.reveal_search_target("communications.access.private_chat.toggle")
        comm.access.alerts.click()
        comm.access.private_chat.toggle.click()
        comm.access.private_chat.name.setText("Matcha")
        comm.reveal_search_target("communications.guests.number")
        comm.guests.number.setText(OTHER)
        comm.guests.add.click()
        comm.guests.name.setText("Mochi")
        bot.source.send_text.assert_not_awaited()
        save_settings(comm.get_settings())
        assert not slot.read(access.ALERTS)
        assert OTHER not in slot.read(guests.SETTING)
        service.apply()
        await asyncio.gather(*listener._changes)
        await until(lambda: bot.source.send_text.await_count == 2)
        by_recipient = dict(call.args for call in bot.source.send_text.await_args_list)
        assert set(by_recipient) == {OWNER, OTHER}
        assert by_recipient[OWNER].startswith("Hey! 👋 I'm Matcha, your personal AI assistant.")
        assert by_recipient[OTHER].startswith("Hey! 👋 I'm Mochi, an AI assistant.")
        assert "Matcha" not in by_recipient[OTHER]
        assert not listener._session.history and not listener._session.guests.inboxes
        assert not listener.welcomes.pending and not listener.welcomes._drafts
        assert not model.called
        slot.other.device().source.send_text.assert_not_awaited()
        first = bot.source
        service.apply()
        await asyncio.gather(*listener._changes)
        assert first.send_text.await_count == 2
        listener.clear_memory()
        save_settings(slot.store({access.OWNER_CHAT: opt_in(role, typing=False)}))
        service.apply()
        await asyncio.gather(*listener._changes)
        await until(lambda: listener.listening_to_owner)
        assert not listener.welcomes.pending
        bot.source.send_text.assert_not_awaited()
        await service.stop()
        service.start()
        await until(lambda: listener.listening_to_owner)
        assert not listener.welcomes.pending
        bot.source.send_text.assert_not_awaited()
    finally:
        await service.stop()


async def test_approve_uses_only_saved_preferences_and_keeps_manual_draft(qtbot, linked):
    role, _ = configure(linked)
    policy = guests.Guests(grant=role.guest_grant, requests=True, name="Matcha")
    save_settings({guests.SETTING: policy.model_dump_json()})
    service = chat.chat_service()
    bot = Slot.PRIMARY.device()
    service.start()
    try:
        await until(lambda: service.connected)
        await bot.source.receive(text(B, "!access"))
        page = open_page(qtbot)
        page.show()
        panel = page.communications
        panel.reveal_search_target("communications.guests.number")
        ui = panel.guests
        ui.name.setText("Draft")
        ui.typing.click()
        ui.number.setText(OTHER)
        ui.add.click()
        ui.pending.setCurrentIndex(1)
        ui.allow.click()
        await until(lambda: bot.source.send_text.await_count == 1)
        recipient, body = bot.source.send_text.await_args.args
        assert recipient == B.lid and "Matcha" in body and "Draft" not in body
        saved = guests.Guests.read(Slot.PRIMARY.read(guests.SETTING), role)
        assert saved == policy.model_copy(update={"approved": (SECOND,)})
        save_settings(panel.get_settings())
        service.apply()
        await asyncio.gather(*service._changes)
        await until(lambda: bot.source.send_text.await_count == 1)
        recipient, body = bot.source.send_text.await_args.args
        assert recipient == OTHER and "Draft" in body
        assert not service.welcomes.pending
    finally:
        await service.stop()


async def test_two_consecutive_approvals_while_first_ack_is_pending(linked):
    role, _ = configure(linked)
    policy = guests.Guests(grant=role.guest_grant, requests=True)
    save_settings({guests.SETTING: policy.model_dump_json()})
    service = chat.chat_service()
    bot = Slot.PRIMARY.device()
    resume = asyncio.Event()

    async def send(recipient, _body):
        if recipient == OTHER:
            await resume.wait()
            return ProviderResult(success=False)
        return ProviderResult(success=True, provider_message_id="confirmed")

    service.start()
    try:
        await until(lambda: service.connected)
        bot.source.send_text.side_effect = send
        for sender in (A, B):
            await bot.source.receive(text(sender, "!access"))
        assert service.approve_request(policy.grant, FIRST)
        assert not service.approve_request(policy.grant, FIRST)
        await until(lambda: bot.source.send_text.await_count == 1)
        assert service.approve_request(policy.grant, SECOND)
        resume.set()
        await service._session.welcome_task
        assert [c.args[0] for c in bot.source.send_text.await_args_list] == [OTHER, B.lid]
        assert "unconfirmed" in service.welcomes.guest_updates[policy.grant, FIRST]
        assert "Welcome sent" in service.welcomes.guest_updates[policy.grant, SECOND]
        service.apply()
        await asyncio.gather(*service._changes)
        assert bot.source.send_text.await_count == 2
        assert not service.welcomes.pending
    finally:
        resume.set()
        await service.stop()


@pytest.mark.parametrize("change", ["dismiss", "relink", "revoke", "grant", "write_failed"])
async def test_stale_request_cannot_grant_access_or_send(linked, change, monkeypatch):
    role, _ = configure(linked)
    policy = guests.Guests(grant=role.guest_grant, requests=True)
    save_settings({guests.SETTING: policy.model_dump_json()})
    service = chat.chat_service()
    bot = Slot.PRIMARY.device()
    service.start()
    try:
        await until(lambda: service.connected)
        await bot.source.receive(text(A, "!access"))
        grant = policy.grant
        if change == "dismiss":
            service.requests.dismiss(grant, FIRST)
        elif change == "relink":
            bot.account = "15550005555"
        elif change == "revoke":
            save_settings({access.SETTING: "{}"})
        elif change == "grant":
            grant = "0" * 64
        else:
            monkeypatch.setattr(chat, "save_settings", lambda _data: None)
        assert not service.approve_request(grant, FIRST)
        assert Slot.PRIMARY.read(guests.SETTING) == policy.model_dump_json()
        assert not service.welcomes.pending
        bot.source.send_text.assert_not_awaited()
    finally:
        await service.stop()


async def test_hidden_owner_and_guest_use_authenticated_ids_only(linked):
    service = chat.chat_service()
    service.start()
    bot = Slot.PRIMARY.device()
    check = access.OwnerCheck(chat.account_key(bot))
    assert check.receive(message(check.code, sender=LID))
    hidden = check.sender
    role, number = check.confirm(bot)
    assert not number
    service.welcomes.stage(role.chat_grant, role.owner, hidden)
    service.welcomes.stage(role.guest_grant, SECOND, B)
    policy = guests.Guests(grant=role.guest_grant, approved=(SECOND,), name="Kiwi")
    save_settings(
        {
            "stt_language": "fr",
            access.SETTING: role.model_dump_json(),
            access.NUMBER: OTHER,
            access.OWNER_CHAT: opt_in(role),
            guests.SETTING: policy.model_dump_json(),
        }
    )
    try:
        service.apply()
        await until(lambda: service.connected and bot.source.send_text.await_count == 2)
        sent = dict(call.args for call in bot.source.send_text.await_args_list)
        assert set(sent) == {LID, B.lid}
        assert "Je suis Matcha, ton assistant IA personnel" in sent[LID]
        assert "Je suis Kiwi, un assistant IA" in sent[B.lid]
    finally:
        await service.stop()


async def test_stale_number_and_revoked_guest_never_get_a_welcome(linked):
    service = chat.chat_service()
    bot = Slot.PRIMARY.device()
    role = verified(bot)
    service.start()
    service.welcomes.stage(role.guest_grant, FIRST, A)
    save_settings(
        {
            access.SETTING: role.model_dump_json(),
            access.NUMBER: OTHER,
            access.OWNER_CHAT: opt_in(role),
            guests.SETTING: guests.Guests(
                grant=role.guest_grant, approved=(FIRST,)
            ).model_dump_json(),
        }
    )
    service.apply()
    save_settings({guests.SETTING: "{}"})
    service.apply()
    try:
        await until(lambda: service.listening_to_owner and not service.welcomes.pending)
        bot.source.send_text.assert_not_awaited()
        assert "No verified address" in service.status
        assert not service.welcomes._drafts
    finally:
        await service.stop()


@pytest.mark.parametrize("error", [RuntimeError("secret"), None])
async def test_unconfirmed_welcome_is_not_retried_and_never_blocks_replies(
    linked, monkeypatch, error
):
    class Unconfirmed(MediaSource):
        def __init__(self, device, **kwargs):
            super().__init__(device, **kwargs)
            self.send_text = AsyncMock(
                side_effect=error, return_value=ProviderResult(success=False)
            )

    monkeypatch.setattr(chat, "source_type", lambda: Unconfirmed)
    bot = Slot.PRIMARY.device()
    role = verified(bot)
    service = chat.chat_service()
    service.start()
    save_settings(
        {
            access.SETTING: role.model_dump_json(),
            access.NUMBER: OWNER,
            access.OWNER_CHAT: opt_in(role),
        }
    )
    try:
        service.apply()
        await until(lambda: service.listening_to_owner and "unconfirmed" in service.status)
        assert "secret" not in service.status
        service.apply()
        await asyncio.gather(*service._changes)
        bot.source.send_text.assert_awaited_once()
        assert not service.welcomes.pending
        bot.source.send_text = AsyncMock(
            return_value=ProviderResult(success=True, provider_message_id="ack")
        )
        monkeypatch.setattr(whatsapp_replies, "answer", AsyncMock(return_value="Hello"))
        await bot.source.receive(message("Hi"))
        bot.source.send_text.assert_awaited_once_with(OWNER, "Hello")
    finally:
        await service.stop()


async def test_recheck_approval_while_connecting_and_between_welcomes(linked):
    role = verified(Slot.PRIMARY.device())
    policy = guests.Guests(grant=role.guest_grant, approved=(FIRST, SECOND))
    queue = welcome.Welcomes()
    queue.sync(role, None, None)
    queue.stage(policy.grant, FIRST, A)
    queue.stage(policy.grant, SECOND, B)
    queue.sync(role, None, policy)
    source = Mock(status=SourceStatus.CONNECTING)
    allowed = True

    async def send(*_):
        nonlocal allowed
        allowed = False
        return ProviderResult(success=True, provider_message_id="sent")

    source.send_text = AsyncMock(side_effect=send)
    task = asyncio.create_task(
        queue.deliver(source, lambda: allowed, None, policy, "", {}, media=True)
    )
    await asyncio.sleep(0)
    source.send_text.assert_not_awaited()
    source.status = SourceStatus.CONNECTED
    await task
    source.send_text.assert_awaited_once()
    queue.sync(role, None, None)
    assert not queue.pending


async def test_approval_expires_offline_and_global_pause_never_replays(linked):
    bot = Slot.PRIMARY.device()
    role = verified(bot)
    policy = guests.Guests(grant=role.guest_grant, approved=(FIRST,))
    service = chat.chat_service()
    service.start()
    service.welcomes.stage(role.guest_grant, FIRST, A)
    save_settings(
        {
            access.SETTING: role.model_dump_json(),
            guests.SETTING: policy.model_dump_json(),
            "whatsapp_enabled": False,
        }
    )
    try:
        service.apply()
        assert not service.welcomes.pending and not service.welcomes._drafts
        save_settings({"whatsapp_enabled": True})
        service.apply()
        await until(lambda: service.connected)
        assert not service.welcomes.pending
        bot.source.send_text.assert_not_awaited()
    finally:
        await service.stop()

    queue = welcome.Welcomes()
    queue.sync(role, None, None)
    queue.stage(policy.grant, FIRST, A)
    queue.sync(role, None, policy)
    source = Mock(status=SourceStatus.CONNECTING, send_text=AsyncMock())
    task = asyncio.create_task(
        queue.deliver(source, lambda: True, None, policy, "", {}, media=False)
    )
    await asyncio.sleep(0)
    queue.expire()
    source.status = SourceStatus.CONNECTED
    await task
    assert not queue.pending and "not sent" in queue.guest_problem
    source.send_text.assert_not_awaited()


def test_only_enabled_and_configured_features_are_offered(linked, monkeypatch):
    role = verified(Slot.PRIMARY.device())
    profile = access.OwnerChat.model_validate_json(
        opt_in(role, photos=True, voice_notes=True, web_search=True)
    )
    settings = {"stt_language": "fr", "vc_stt_provider": "local", "vc_stt_model": "local"}
    monkeypatch.setattr(welcome, "is_model_downloaded", lambda model: model == "local")
    monkeypatch.setattr(welcome, "is_available", lambda _: True)
    monkeypatch.setattr(welcome.whatsapp_media, "image_chat_unavailable", lambda _: "")
    monkeypatch.setattr(welcome, "tools_enabled", lambda *_: True)
    monkeypatch.setattr(welcome.whatsapp_search, "configured", lambda _: object())
    full = welcome.introduction(settings, profile, media=True)
    assert all(item in full for item in ("Matcha", "photo", "note vocale", "Web"))
    monkeypatch.setattr(welcome, "tools_enabled", lambda *_: False)
    monkeypatch.setattr(welcome.whatsapp_media, "image_chat_unavailable", lambda _: "no vision")
    for body in (
        welcome.introduction(settings, profile, media=False),
        welcome.introduction({**settings, "vc_stt_model": ""}, profile, media=True),
        welcome.introduction(settings, guests.Guests(grant=role.guest_grant), media=True),
    ):
        assert not any(item in body for item in ("photo", "note vocale", "Web"))
