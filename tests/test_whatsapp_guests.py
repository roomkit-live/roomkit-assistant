"""Local approvals and private guest conversations, with synthetic senders and models."""

import asyncio
from unittest.mock import AsyncMock, Mock, call

import pytest
from roomkit.providers.ai import AIResponse
from roomkit.providers.ai.mock import MockAIProvider
from test_whatsapp_access import GROUP, LID, MATCHA, OTHER, OWNER, message, verified
from test_whatsapp_accounts import DualSource, configure, make_device, open_page
from test_whatsapp_chat import action, until
from test_whatsapp_owner_chat import opt_in

from roomkit_assistant import phone_tools, whatsapp_replies, whatsapp_search
from roomkit_assistant import whatsapp_access as access
from roomkit_assistant import whatsapp_chat as chat
from roomkit_assistant import whatsapp_guests as guests
from roomkit_assistant.settings import save_settings
from roomkit_assistant.whatsapp_accounts import Slot

A = access.Sender(OTHER, "876543@lid")
B = access.Sender("", "432109@lid")
FIRST = access.Identity.from_sender(A)
SECOND = access.Identity.from_sender(B)


def text(sender=A, body="Hello", **kwargs):
    return message(body, sender=sender.number or sender.lid, raw=sender.lid, **kwargs)


@pytest.fixture
def linked(monkeypatch, tmp_path):
    devices = {
        Slot.PRIMARY: make_device(tmp_path / "first", MATCHA),
        Slot.SECOND: make_device(tmp_path / "second", OWNER[1:]),
    }
    monkeypatch.setattr(phone_tools, "linked_device", devices.__getitem__)
    monkeypatch.setattr(chat, "chat_service", Mock(return_value=chat.WhatsAppChat()))
    monkeypatch.setattr(chat, "source_type", lambda: DualSource)
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    monkeypatch.setattr(guests, "text_chat_unavailable", lambda _: "")
    save_settings({"whatsapp_enabled": True})
    return devices


@pytest.fixture
async def active(linked, monkeypatch):
    bot = Slot.PRIMARY.device()
    role = verified(bot)
    policy = guests.Guests(
        grant=role.guest_grant, requests=True, approved=(FIRST, SECOND), name="Matcha"
    )
    save_settings(
        {
            access.SETTING: role.model_dump_json(),
            access.OWNER_CHAT: opt_in(role),
            guests.SETTING: policy.model_dump_json(),
            "system_prompt": "Owner secret",
            "text_llm_provider": "openai",
        }
    )
    model = MockAIProvider(responses=["owner response", "first", "second", "follow-up"])
    model.close = AsyncMock()
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", Mock(return_value=model))
    service = chat.chat_service()
    service.start()
    try:
        await until(lambda: service.connected)
        yield service, bot.source, model, policy
    finally:
        await service.stop()


async def test_guest_history_is_private_with_no_owner_instructions_or_tools(active, monkeypatch):
    service, source, model, _ = active
    source.send_rich = AsyncMock()
    source.send_self_poll = AsyncMock()
    source.react_to_self = AsyncMock()
    await source.receive(message("personal"))
    guests_online = service._session.guests
    web = Mock()
    monkeypatch.setattr(whatsapp_search, "configured", web)
    # Same message ID in three conversations must be scoped to its sender.
    await source.receive(text(A, "first private text"))
    await guests_online.inboxes[FIRST].task
    await source.receive(text(A, "duplicate"))
    await source.receive(text(B, "different person"))
    await guests_online.inboxes[SECOND].task
    await source.receive(text(access.Sender("", A.lid), "follow up", mid="next"))
    await guests_online.inboxes[FIRST].task
    assert source.send_text.await_args_list == [
        call(OWNER, "owner response"),
        call(OTHER, "first"),
        call(B.lid, "second"),
        call(A.lid, "follow-up"),
    ]
    assert [m.content for m in service._session.history] == ["personal", "owner response"]
    assert [[m.content for m in ctx.messages] for ctx in model.calls[1:]] == [
        ["first private text"],
        ["different person"],
        ["first private text", "first", "follow up"],
    ]
    assert "Owner secret" in model.calls[0].system_prompt
    for ctx in model.calls[1:]:
        assert "Matcha" in ctx.system_prompt and "Owner secret" not in ctx.system_prompt
        assert not ctx.tools
    web.assert_not_called()
    source.react_to_self.assert_not_awaited()
    source.send_self_poll.assert_not_awaited()
    source.send_rich.assert_not_awaited()


async def test_only_accepted_guest_messages_are_marked_as_read(active):
    service, source, _, _ = active
    source.mark_read = AsyncMock(return_value="sent")
    for rejected in (
        text(access.Sender("+14165555555", "111@lid")),
        text(A, is_offline=True),
        text(A, "", private_media="photo"),
    ):
        await source.receive(rejected)
    source.mark_read.assert_not_awaited()
    accepted = text(A, "Hello")
    await source.receive(accepted)
    await service._session.guests.inboxes[FIRST].task
    source.mark_read.assert_awaited_once_with(accepted)
    source.send_text.assert_awaited_once()


async def test_conflicting_aliases_unknown_and_invalid_traffic_do_nothing(active):
    service, source, model, policy = active
    for event in [
        text(access.Sender(OTHER, B.lid)),
        text(access.Sender(OWNER, A.lid)),
        text(access.Sender(OTHER, LID)),
        text(access.Sender(OTHER, "123@lid")),
        text(access.Sender("+" + MATCHA, "123@lid"), "!access"),
        text(access.Sender("+14165555555", "111@lid")),
        text(A, group=GROUP),
        text(A, chat_jid="555@lid"),
        text(A, is_offline=True),
        text(A, is_from_me=True),
        text(A, button_message_id="card", callback_data="1"),
        text(A, poll_id="fake"),
        text(A, group_media="photo"),
        text(A, mid=""),
        text(A, "x" * 4097),
        text(A, "!access"),
        text(B, "!accès"),
    ]:
        await source.receive(event)
    assert not service._session.guests.inboxes
    assert not service.requests.pending(policy.grant)
    assert not model.calls
    source.send_text.assert_not_awaited()
    source.send_typing.assert_not_awaited()


@pytest.mark.parametrize("slot", list(Slot))
async def test_request_review_approval_fresh_message_and_revocation(
    qtbot, linked, slot, monkeypatch
):
    role, _ = configure(linked, slot)
    bot = slot.device()
    old = slot.read("whatsapp_groups")
    page = open_page(qtbot)
    comm = page.communications
    page.show()
    comm.reveal_search_target("communications.guests.number")
    assert comm.whatsapp.slot is slot and comm.views.bar.currentIndex() == 2
    ui = comm.guests
    assert not ui.requests.isChecked() and not ui.remove.isEnabled()
    ui.requests.click()
    ui.name.setText("Matcha")
    ui.typing.click()
    save_settings(comm.get_settings())
    assert slot.other.read(guests.SETTING) == "{}"
    assert slot.read(access.SETTING) == role.model_dump_json()
    assert slot.read("whatsapp_groups") == old
    model = MockAIProvider(responses=["Bonjour"])
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", Mock(return_value=model))
    service = chat.chat_service()
    listener = service.for_slot(slot)
    service.start()
    try:
        await until(lambda: listener.connected)
        for ignored in [
            text(A, "Hello"),
            text(A, "!access please"),
            text(A, "!access", group=GROUP),
            text(A, "!access", is_offline=True),
            text(A, "!access", is_from_me=True),
            text(A, "!access", button_message_id="card"),
            text(A, "!access", chat_jid="777@lid"),
            text(access.Sender(OWNER, LID), "!access"),
        ]:
            await bot.source.receive(ignored)
        assert not listener.requests.pending(role.guest_grant)
        for event in (text(A, " !access "), text(A, "!access"), text(B, "!accès")):
            await bot.source.receive(event)
        assert len(listener.requests.pending(role.guest_grant)) == 2
        assert not model.calls and not listener._session.guests.inboxes
        bot.source.send_typing.assert_not_awaited()
        bot.source.send_text.assert_not_awaited()
        ui._update()
        assert ui.pending.count() == 3 and not ui.allow.isEnabled()
        assert comm.views.bar.tabText(2) == "Guests (2)"
        ui.pending.setCurrentIndex(2)
        ui.dismiss.click()
        assert list(listener.requests.pending(role.guest_grant)) == [FIRST]
        ui.pending.setCurrentIndex(1)
        assert OTHER in ui.pending.currentText()
        session = listener._session
        original = bot.source
        ui.allow.click()
        assert ui.remove.isEnabled()
        assert "Approved" in ui.feedback.text() and "Sending" in ui.feedback.text()
        assert not listener.requests.pending(role.guest_grant)
        assert ui.pending.count() == 1 and not ui.allow.isEnabled()
        raw = slot.read(guests.SETTING)
        assert all(value not in raw for value in (OTHER, A.lid, OWNER, "!access"))
        assert guests.Guests.read(raw, role).approved == (FIRST,)
        await until(lambda: original.send_text.await_count == 1)
        ui._update()
        assert "Welcome sent" in ui.feedback.text()
        assert listener._session is session and bot.source is original
        assert slot.other.read(guests.SETTING) == "{}"
        slot.other.device().source.send_text.assert_not_awaited()
        recipient, welcome = bot.source.send_text.await_args.args
        assert recipient == OTHER and "Matcha" in welcome and "👋" in welcome
        assert not any(item in welcome for item in ("personal", "personnel", "📷", "🎙", "🔎"))
        assert not model.calls and not listener._session.guests.inboxes
        await bot.source.receive(text(A, "Bonjour"))
        await listener._session.guests.inboxes[FIRST].task
        assert bot.source.send_text.await_args_list == [
            call(OTHER, welcome),
            call(OTHER, "Bonjour"),
        ]
        bot.source.send_typing.assert_not_awaited()
        # Done must neither send again nor discard the existing conversation.
        save_settings(comm.get_settings())
        service.apply()
        await asyncio.gather(*listener._changes)
        assert listener._session is session and original.send_text.await_count == 2
        ui.requests.click()
        save_settings(comm.get_settings())
        service.apply()
        await asyncio.gather(*listener._changes)
        await until(lambda: listener.connected)
        bot.source.send_text.assert_not_awaited()
        await bot.source.receive(text(B, "!access"))
        assert not listener.requests.pending(role.guest_grant)
        reopened = open_page(qtbot)
        reopened.communications.reveal_search_target("communications.guests.number")
        restored = reopened.communications.guests
        assert "0987" in restored.approved.currentText()
        restored.remove.click()
        save_settings(reopened.communications.get_settings())
        assert slot.read(guests.SETTING) == "{}"
        await bot.source.receive(text(A, "after removal", mid="after"))
        assert len(model.calls) == 1
        assert slot.read("whatsapp_groups") == old
    finally:
        await service.stop()


def test_manual_number_requires_verified_owner_and_resets_on_owner_removal(linked, qtbot):
    assistant = Slot.PRIMARY.device()
    unverified = access.Access(account=access.account_key(assistant), role="assistant")
    save_settings({access.SETTING: unverified.model_dump_json()})
    page = open_page(qtbot)
    comm = page.communications
    ui = comm.guests
    assert not ui.add.isEnabled() and not ui.requests.isEnabled()
    role = verified(assistant)
    comm.access._set(role, OWNER)
    assert ui.add.isEnabled()
    for bad in ("invalid", OTHER[1:], OWNER, "+" + MATCHA):
        ui.number.setText(bad)
        ui.add.click()
        assert not ui.remove.isEnabled()
    for number in ("+1 (202) 555-0987", OTHER):
        ui.number.setText(number)
        ui.add.click()
    assert ui.approved.count() == 1
    policy = guests.Guests.read(ui.serialize(), role)
    assert policy.approved[0].phone == A.phone_key
    assert not policy.approved[0].lid and not policy.requests
    comm.accounts.setCurrentIndex(1)
    assert not comm.views.bar.isTabVisible(2)
    assert comm.get_settings()[guests.SETTING] == policy.model_dump_json()
    comm.accounts.setCurrentIndex(0)
    comm.access.remove.click()
    assert comm.get_settings()[guests.SETTING] == "{}"


async def test_revocation_blocks_queued_and_in_flight_replies(active):
    service, source, model, _ = active
    started, resume = asyncio.Event(), asyncio.Event()

    async def answer(ctx):
        started.set()
        await resume.wait()
        return AIResponse(content="too late")

    model.generate = AsyncMock(side_effect=answer)
    await source.receive(text(A))
    await asyncio.wait_for(started.wait(), 2)
    await source.receive(text(A, mid="next"))
    save_settings({guests.SETTING: "{}"})
    resume.set()
    await service._session.guests.inboxes[FIRST].task
    source.send_text.assert_not_awaited()
    assert model.generate.await_count == 1


async def test_guest_cannot_invoke_tools(active):
    service, source, model, _ = active
    model.generate = AsyncMock(
        return_value=action("whatsapp_poll", question="Q", choices=["A", "B"])
    )
    source.send_self_poll = AsyncMock()
    await source.receive(text(A))
    await service._session.guests.inboxes[FIRST].task
    source.send_text.assert_not_awaited()
    source.send_self_poll.assert_not_awaited()


async def test_requests_expire_and_cannot_be_transferred(linked, monkeypatch):
    role = verified(Slot.PRIMARY.device())
    policy = guests.Guests(grant=role.guest_grant, requests=True)
    requests = guests.Requests()
    requests.sync(policy)
    monkeypatch.setattr(guests, "_REQUEST_TTL", 0)
    requests.add(policy.grant, A)
    await until(lambda: not requests._waiting)
    assert not requests.pending(policy.grant)
    monkeypatch.setattr(guests, "_REQUEST_TTL", 3600)
    requests.add(policy.grant, A)
    other = verified(Slot.PRIMARY.device())
    assert not guests.Guests.read(policy.model_dump_json(), other)
    assert not requests.pending(other.guest_grant)
    requests.sync(guests.Guests(grant=other.guest_grant, requests=True))
    assert not requests.pending(other.guest_grant)
    for invalid in [
        (FIRST, FIRST),
        (access.Identity.from_sender(access.Sender(OWNER, "")),),
        (access.Identity.from_sender(access.Sender("+" + MATCHA, "")),),
    ]:
        raw = policy.model_copy(update={"approved": invalid}).model_dump_json()
        assert not guests.Guests.read(raw, role)


async def test_requests_need_no_model_and_stop_with_whatsapp(linked, monkeypatch):
    bot = Slot.PRIMARY.device()
    role = verified(bot)
    policy = guests.Guests(grant=role.guest_grant, requests=True)
    save_settings(
        {access.SETTING: role.model_dump_json(), guests.SETTING: policy.model_dump_json()}
    )
    create = Mock(side_effect=AssertionError("No model for invitations"))
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "disabled")
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", create)
    service = chat.chat_service()
    service.start()
    try:
        await until(lambda: service.connected)
        assert not service.listening_to_owner
        await bot.source.receive(text(A, "!access"))
        assert service.requests.pending(role.guest_grant) == {FIRST: A}
        save_settings({"whatsapp_enabled": False})
        service.apply()
        await until(lambda: not service.connected)
        assert not service.requests.pending(role.guest_grant)
        create.assert_not_called()
        bot.source.send_text.assert_not_awaited()
    finally:
        await service.stop()


async def test_manually_allowed_phone_can_chat_without_owner_or_group_grants(linked, monkeypatch):
    bot = Slot.PRIMARY.device()
    role = verified(bot)
    phone = access.Identity.from_sender(access.Sender(OTHER, ""))
    policy = guests.Guests(grant=role.guest_grant, approved=(phone,))
    save_settings(
        {access.SETTING: role.model_dump_json(), guests.SETTING: policy.model_dump_json()}
    )
    model = MockAIProvider(responses=["OK"])
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", Mock(return_value=model))
    service = chat.chat_service()
    service.start()
    try:
        await until(lambda: service.connected)
        assert not service.listening_to_owner and not bot.source.groups
        await bot.source.receive(message("Owner has not opted in"))
        await bot.source.receive(text(access.Sender("", A.lid), "Unverified alias"))
        await bot.source.receive(text(B, "!access"))
        assert not service.requests.pending(role.guest_grant)
        await bot.source.receive(text(A, "Direct"))
        await service._session.guests.inboxes[phone].task
        bot.source.send_text.assert_awaited_once_with(OTHER, "OK")
        assert [m.content for m in model.calls[0].messages] == ["Direct"]
        await service.unlink(role.account)
        assert Slot.PRIMARY.read(guests.SETTING) == "{}"
    finally:
        await service.stop()


async def test_request_queue_is_bounded_and_isolated_per_verification(linked):
    role = verified(Slot.PRIMARY.device())
    policy = guests.Guests(grant=role.guest_grant, requests=True)
    requests = guests.Requests()
    requests.sync(policy)
    for i in range(100):
        requests.add(policy.grant, access.Sender("", f"{i + 1}@lid"))
    assert len(requests.pending(policy.grant)) == 32
    assert not requests.pending("wrong")
    requests.sync(None)
    assert not requests.pending(policy.grant)
