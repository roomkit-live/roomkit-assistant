"""Owner-only private WhatsApp conversations. All network and model traffic is simulated."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from roomkit.providers.ai import AIResponse
from roomkit.providers.ai.mock import MockAIProvider
from test_whatsapp_access import GROUP, LID, MATCHA, OTHER, OWNER, message, settings_for, verified
from test_whatsapp_accounts import DualSource, configure, make_device, open_page
from test_whatsapp_chat import action, interactions, until

from roomkit_assistant import phone_tools, whatsapp_search
from roomkit_assistant import whatsapp_access as access
from roomkit_assistant import whatsapp_chat as chat
from roomkit_assistant import whatsapp_groups as groups
from roomkit_assistant.message_backends import enabled_services
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.whatsapp_accounts import Slot


@pytest.fixture
def pair(monkeypatch, tmp_path):
    devices = {
        Slot.PRIMARY: make_device(tmp_path / Slot.PRIMARY.value, MATCHA),
        Slot.SECOND: make_device(tmp_path / Slot.SECOND.value, OWNER[1:]),
    }
    monkeypatch.setattr(phone_tools, "linked_device", devices.__getitem__)
    monkeypatch.setattr(chat, "chat_service", Mock(return_value=chat.WhatsAppChat()))
    monkeypatch.setattr(chat, "source_type", lambda: DualSource)
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    monkeypatch.setattr(groups, "text_chat_unavailable", lambda _: "")
    return devices


def opt_in(role, **kwargs):
    return access.OwnerChat(grant=role.chat_grant, name="Matcha", **kwargs).model_dump_json()


@pytest.fixture
async def private(pair, monkeypatch):
    role = verified(Slot.PRIMARY.device())
    save_settings(
        {
            "whatsapp_enabled": True,
            access.SETTING: role.model_dump_json(),
            access.OWNER_CHAT: opt_in(role),
            "text_llm_provider": "openai",
        }
    )
    model = MockAIProvider(responses=["Bonjour", "Très bien"])
    model.close = AsyncMock()
    monkeypatch.setattr(chat, "create_ai_provider", Mock(return_value=model))
    service = chat.chat_service()
    service.start()
    try:
        await until(lambda: service.listening_to_owner)
        yield service, Slot.PRIMARY.device().source, model, role
    finally:
        await service.stop()


@pytest.mark.parametrize("slot", list(Slot))
def test_toggle_belongs_to_verified_account_and_is_independent_of_alerts(qtbot, pair, slot):
    role, _ = configure(pair, slot)
    page = open_page(qtbot)
    ui = page.communications
    ui.reveal_search_target("communications.access.private_chat.toggle")
    assert ui.whatsapp.slot is slot
    widget = ui.access.private_chat
    assert widget.isVisibleTo(page) and widget.toggle.isEnabled()
    assert not widget.toggle.isChecked() and widget.options.isHidden()
    assert ui.access.alerts.isChecked()
    ui.access.alerts.click()
    widget.toggle.click()
    assert widget.typing.isChecked() and not widget.web_search.isChecked()
    widget.name.setText("  Matcha  ")
    widget.typing.click()
    widget.web_search.click()
    ui.accounts.setCurrentIndex(int(slot is Slot.PRIMARY))
    assert ui.access.personal and ui.access.private_chat.isHidden()
    save_settings(ui.get_settings())
    assert slot.other.read(access.OWNER_CHAT) == "{}"
    assert not slot.read(access.ALERTS)
    assert slot.read(access.SETTING) == role.model_dump_json()
    assert groups.Grants.read(slot.read(groups.SETTING))
    raw = slot.read(access.OWNER_CHAT)
    assert access.OwnerChat.read(raw, role) == access.OwnerChat(
        grant=role.chat_grant, name="Matcha", typing=False, web_search=True
    )
    assert not any(value in raw for value in (OWNER, LID, MATCHA))
    reopened = open_page(qtbot)
    comm = reopened.communications
    comm.accounts.setCurrentIndex(int(slot is Slot.SECOND))
    assert comm.access.private_chat.toggle.isChecked()
    assert comm.access.private_chat.name.text() == "Matcha"
    comm.access.remove.click()
    assert not comm.access.private_chat.toggle.isEnabled()
    assert comm.get_settings()[slot.key(access.OWNER_CHAT)] == "{}"


async def test_only_live_authenticated_owner_text_reaches_typing_or_model(private, monkeypatch):
    service, source, model, _ = private
    interactions(source)
    web = Mock(side_effect=AssertionError("No web access was granted"))
    monkeypatch.setattr(whatsapp_search, "configured", web)
    assert not source.groups and not service.listening_to_self
    assert not enabled_services(load_settings(), frozenset())
    assert not load_settings()[access.NUMBER] and not load_settings()[access.ALERTS]
    for rejected in (
        message("Unknown", sender=OTHER, raw="9876@lid"),
        message("Wrong number", sender=OTHER),
        message("Wrong ID", raw="9876@lid"),
        message("Misdirected", chat_jid=OTHER[1:] + "@s.whatsapp.net"),
        message("Unknown sender", sender="Owner"),
        message("Spoofed room", group_jid=GROUP),
        message("Incomplete metadata", is_group=None),
        message("Offline", is_offline=True),
        message("Echo", is_from_me=True),
        message("Group", group=GROUP),
        message("Poll", poll_id="unknown"),
        message("Button", button_message_id="unknown", callback_data="0"),
        message("Photo", group_media="photo"),
        message(""),
        message(" " * 16),
        message("x" * 4097),
    ):
        await source.receive(rejected)
    assert not model.calls and not service._session.history
    source.send_typing.assert_not_awaited()
    source.send_text.assert_not_awaited()
    await source.receive(message("Salut"))
    await source.receive(message("Salut"))
    await source.receive(message("Et toi ?", sender=LID, mid="two"))
    assert source.send_text.await_args_list == [call(OWNER, "Bonjour"), call(LID, "Très bien")]
    assert source.send_typing.await_args_list == [
        call(OWNER, is_typing=True),
        call(OWNER, is_typing=False),
        call(LID, is_typing=True),
        call(LID, is_typing=False),
    ]
    assert len(model.calls) == 2
    context = model.calls[-1]
    assert "Matcha" in context.system_prompt and "verified owner" in context.system_prompt
    assert [m.content for m in context.messages] == ["Salut", "Bonjour", "Et toi ?"]
    assert {tool.name for tool in context.tools} == {"whatsapp_ask_choice", "whatsapp_share_links"}
    web.assert_not_called()
    source.react_to_self.assert_not_awaited()
    source.send_self_poll.assert_not_awaited()


def test_only_authenticated_addresses_can_receive_replies(pair):
    account = chat.account_key(Slot.PRIMARY.device())
    for number, lid, target in [(OWNER, "", OWNER), ("", LID, LID)]:
        role = access.Access(
            account=account,
            role="assistant",
            owner=access.Owner.from_sender(access.Sender(number, lid)),
        )
        assert role.private_recipient(message("Hello")) == target
        assert not role.private_recipient(message("Hello", sender="+" + MATCHA))
        assert not role.private_recipient(message("Hello", group=GROUP))
        assert not role.private_recipient(message("Hello", sender=OTHER, raw="222@lid"))
        assert not role.private_recipient(message("Hello", is_from_me=True))


async def test_reply_buttons_require_owner_and_latest_private_card(private):
    service, source, model, _ = private
    interactions(source)
    model.generate = AsyncMock(
        side_effect=[
            action("whatsapp_ask_choice", question="Thé ?", choices=["Oui", "Non"]),
            AIResponse(content="Voilà"),
        ]
    )
    await source.receive(message("Une question"))
    assert source.send_rich.await_args.args[0] == OWNER
    assert service._session.pending
    for fields in ({"sender": OTHER}, {"callback_data": "1"}, {"button_message_id": "old"}):
        meta = {"button_message_id": "card", "callback_data": "0"} | fields
        await source.receive(message("Oui", mid="bad", **meta))
    source.send_text.assert_not_awaited()
    assert model.generate.await_count == 1
    await source.receive(message("Oui", mid="good", button_message_id="card", callback_data="0"))
    source.send_text.assert_awaited_once_with(OWNER, "Voilà")
    assert not service._session.pending


@pytest.mark.parametrize(
    "change", ["disable", "replace", "reverify", "remove", "global", "relink"]
)
async def test_revocation_during_generation_blocks_reply(private, monkeypatch, change):
    service, source, _, role = private

    async def revoke(*_):
        device = Slot.PRIMARY.device()
        if change == "disable":
            save_settings({access.OWNER_CHAT: "{}"})
        elif change == "global":
            save_settings({"whatsapp_enabled": False})
        elif change == "relink":
            device.account = OTHER[1:]
        elif change == "remove":
            save_settings({access.SETTING: access.UNASSIGNED})
        else:
            replacement = (
                verified(device)
                if change == "reverify"
                else role.model_copy(
                    update={"owner": access.Owner.from_sender(access.Sender(OTHER, ""))}
                )
            )
            save_settings({access.SETTING: replacement.model_dump_json()})
        return "Revoked"

    monkeypatch.setattr(chat, "_answer", revoke)
    await source.receive(message("Bonjour"))
    assert not service._session.history and not service._session.allowed()
    if change in {"replace", "reverify"}:
        assert not chat._Permissions.read(Slot.PRIMARY)
    source.send_text.assert_not_awaited()


@pytest.mark.parametrize("slot", list(Slot))
async def test_private_group_and_personal_chat_do_not_mix(pair, slot, monkeypatch):
    role, _ = configure(pair, slot)
    save_settings(
        slot.store(
            {
                access.OWNER_CHAT: opt_in(role, typing=False, web_search=True),
                groups.SETTING: settings_for(role, audience="everyone")[groups.SETTING],
            }
        )
    )
    bot, human = slot.device(), slot.other.device()
    mock = MockAIProvider(responses=["Direct", "Note"])
    mock.close = AsyncMock()
    monkeypatch.setattr(chat, "create_ai_provider", Mock(return_value=mock))
    monkeypatch.setattr(chat, "tools_enabled", lambda *_: True)
    web = Mock(return_value=None)
    monkeypatch.setattr(whatsapp_search, "configured", web)
    monkeypatch.setattr(groups.GroupRoom, "_answer", AsyncMock(return_value="Shared"))
    service = chat.chat_service()
    listener = service.for_slot(slot)
    service.start()
    try:
        await until(
            lambda: listener.listening_to_owner and service.for_slot(slot.other).listening_to_self
        )
        await bot.source.receive(message("Member", sender=OTHER, raw="456@lid"))
        assert listener._session.notes.task is None
        await bot.source.receive(message("Private"))
        await listener._session.notes.task
        bot.source.send_typing.assert_not_awaited()
        bot.source.send_text.assert_awaited_once_with(OWNER, "Direct")
        web.assert_called_once()
        group = message("Matcha ?", group=GROUP, sender=OTHER, raw="456@lid")
        await bot.source.receive(group)
        room = listener._session.groups[groups.group_key(GROUP)]
        await room.inbox.task
        assert bot.source.sent == [(group, "*Matcha · AI*\nShared")]
        await human.source.receive(message("Personal", is_from_me=True))
        human.source.send_text.assert_awaited_once_with(OWNER, "Note")
        assert [[m.content for m in ctx.messages] for ctx in mock.calls] == [
            ["Private"],
            ["Personal"],
        ]
        assert [m.content for m in listener._session.history] == ["Private", "Direct"]
        await listener.unlink(role.account)
        assert slot.read(access.OWNER_CHAT) == "{}"
        assert service.for_slot(slot.other).listening_to_self
    finally:
        await service.stop()


@pytest.mark.parametrize("bad", ["{}", "{", "true", '{"typing":true}', "null"])
async def test_missing_or_malformed_consent_never_starts_private_chat(pair, bad):
    role = verified(Slot.PRIMARY.device())
    save_settings(
        {
            "whatsapp_enabled": True,
            access.SETTING: role.model_dump_json(),
            access.ALERTS: True,
            access.NUMBER: OWNER,
            access.OWNER_CHAT: bad,
            chat.SETTING: role.account,
        }
    )
    service = chat.chat_service()
    service.start()
    try:
        await asyncio.gather(*service._changes)
        assert not service.connected and Slot.PRIMARY.device().source is None
    finally:
        await service.stop()


async def test_real_source_private_owner_with_hidden_number(tmp_path, monkeypatch):
    storage = pytest.importorskip("roomkit_providers.whatsapp.personal.device")
    if not chat.source_type():
        pytest.skip("A live-only source is required")
    monkeypatch.setattr("roomkit_assistant.paths.data_dir", lambda: tmp_path)
    directory = tmp_path / Slot.SECOND.value
    directory.mkdir()
    (directory / "device.db").touch()
    (directory / "account").write_text(MATCHA)
    service = chat.WhatsAppChat()
    monkeypatch.setattr(chat, "chat_service", lambda: service)
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    check = access.OwnerCheck(chat.account_key(Slot.SECOND.device()))
    assert check.receive(message(check.code, sender=LID))
    role, number = check.confirm(Slot.SECOND.device())
    assert not number
    save_settings(
        {
            "whatsapp_enabled": True,
            **Slot.SECOND.store(
                {
                    access.SETTING: role.model_dump_json(),
                    access.OWNER_CHAT: opt_in(role),
                }
            ),
        }
    )
    model = MockAIProvider(responses=["Bonjour"])
    monkeypatch.setattr(chat, "create_ai_provider", Mock(return_value=model))
    inbox = [
        SimpleNamespace(
            sender_id=sender,
            raw_jid=sender,
            chat_jid=sender,
            is_group=False,
            is_from_me=False,
            is_offline=False,
            message_id=mid,
            poll_id=None,
            button_reply=None,
            timestamp=123,
            push_name="Owner",
            body=body,
        )
        for mid, sender, body in [("one", "875@lid", "stranger"), ("two", LID, "Salut")]
    ]
    peer = Mock(state="ready", finished=True, account=MATCHA)
    peer.read_text.side_effect = lambda: inbox.pop(0) if inbox else None
    peer.send_text.return_value.poll.return_value = ("acknowledged", "out")
    peer.send_typing.return_value.poll.return_value = ("sent", None)
    factory = Mock(return_value=peer)
    monkeypatch.setattr(storage, "Session", factory)
    service.start()
    try:
        await until(lambda: peer.send_text.called)
        assert factory.call_args.args[:2] == (directory, MATCHA)
        assert factory.call_args.kwargs["live_only"]
        assert not factory.call_args.kwargs["self_chat"]
        assert not factory.call_args.kwargs["text_groups"]
        peer.send_text.assert_called_once_with(LID, "Bonjour")
        assert len(model.calls) == 1 and model.calls[0].messages[0].content == "Salut"
    finally:
        await service.stop()
    peer.close.assert_called_once()
