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
from test_whatsapp_groups import jpeg

from roomkit_assistant import (
    phone_tools,
    whatsapp_guests,
    whatsapp_media,
    whatsapp_replies,
    whatsapp_search,
)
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
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", Mock(return_value=model))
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
        message("Caption", private_media="photo"),
        message("", private_media="voice"),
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


async def test_only_accepted_owner_messages_are_marked_as_read(private):
    service, source, model, _ = private
    interactions(source)
    steps = Mock()
    source.mark_read = AsyncMock(return_value="sent")
    steps.attach_mock(source.mark_read, "read")
    steps.attach_mock(source.send_text, "reply")
    for rejected in (
        message("Unknown", sender=OTHER, raw="9876@lid"),
        message("Offline", is_offline=True),
        message("Echo", is_from_me=True),
        message("Group", group=GROUP),
        message("Photo", private_media="photo"),
        message("Button", button_message_id="unknown", callback_data="0"),
    ):
        await source.receive(rejected)
    source.mark_read.assert_not_awaited()
    first = message("Salut")
    await source.receive(first)
    await source.receive(message("Salut"))
    # A failed receipt never holds back the reply.
    source.mark_read.side_effect = RuntimeError
    second = message("Et toi ?", mid="two")
    await source.receive(second)
    assert steps.mock_calls == [
        call.read(first),
        call.reply(OWNER, "Bonjour"),
        call.read(second),
        call.reply(OWNER, "Très bien"),
    ]
    assert len(model.calls) == 2


async def test_only_a_dedicated_account_reports_delivery_and_catches_up(pair, monkeypatch):
    requested = {}

    class ReceiptSource(DualSource):
        def __init__(
            self,
            device,
            *,
            groups,
            live_only,
            self_chat,
            group_media=False,
            delivery_receipts=False,
            offline_grace=0,
        ):
            super().__init__(
                device,
                groups=groups,
                live_only=live_only,
                self_chat=self_chat,
                group_media=group_media,
            )
            requested[device.account] = (live_only, delivery_receipts, offline_grace)

    monkeypatch.setattr(chat, "source_type", lambda: ReceiptSource)
    configure(pair, Slot.PRIMARY)
    bot, personal = (slot.device() for slot in Slot)
    service = chat.chat_service()
    service.start()
    try:
        await until(lambda: all(service.for_slot(slot).connected for slot in Slot))
        assert requested == {
            bot.account: (True, True, 3600),
            personal.account: (True, False, 0),
        }
    finally:
        await service.stop()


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

    monkeypatch.setattr(whatsapp_replies, "answer", revoke)
    await source.receive(message("Bonjour"))
    assert not service._session.history and not service._session.allowed()
    if change in {"replace", "reverify"}:
        assert not chat.Permissions.read(Slot.PRIMARY)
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
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", Mock(return_value=mock))
    monkeypatch.setattr(whatsapp_replies, "tools_enabled", lambda *_: True)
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
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", Mock(return_value=model))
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


def test_existing_private_chat_grants_keep_media_off(pair):
    role = verified(Slot.PRIMARY.device())
    old = access.OwnerChat(grant=role.chat_grant).model_dump_json(
        exclude={"photos", "voice_notes"}
    )
    restored = access.OwnerChat.read(old, role)
    assert restored and not restored.photos and not restored.voice_notes


class MediaSource(DualSource):
    def __init__(self, device, *, private_media=False, **kwargs):
        super().__init__(device, **kwargs)
        self.private_media = private_media
        self.download_private_media = AsyncMock()

    async def download_private_media(self, message):
        raise AssertionError("No private download expected")


@pytest.mark.parametrize("slot", list(Slot))
def test_media_permissions_are_independent_per_owner_and_provider(qtbot, pair, slot, monkeypatch):
    role, _ = configure(pair, slot)
    monkeypatch.setattr(chat, "source_type", lambda: MediaSource)
    page = open_page(qtbot)
    ui = page.communications
    ui.reveal_search_target("communications.access.private_chat.toggle")
    widget = ui.access.private_chat
    widget.toggle.click()
    assert not widget.photos.isChecked() and not widget.voice_notes.isChecked()
    widget.voice_notes.click()
    save_settings(ui.get_settings())
    assert slot.other.read(access.OWNER_CHAT) == "{}"
    saved = access.OwnerChat.read(slot.read(access.OWNER_CHAT), role)
    assert saved.voice_notes and not saved.photos
    monkeypatch.setattr(chat, "source_type", lambda: DualSource)
    reopened = open_page(qtbot)
    older = reopened.communications
    older.reveal_search_target("communications.access.private_chat.toggle")
    options = older.access.private_chat
    assert not options.photos.isEnabled() and not options.voice_notes.isEnabled()
    assert options.voice_notes.isChecked()
    assert access.OwnerChat.read(older.get_settings()[slot.key(access.OWNER_CHAT)], role) == saved
    older.access.remove.click()
    assert not options.voice_notes.isChecked()


@pytest.fixture
async def media_chat(private, monkeypatch):
    service, previous, _, role = private
    monkeypatch.setattr(chat, "source_type", lambda: MediaSource)
    monkeypatch.setattr(whatsapp_media, "image_chat_unavailable", lambda _: "")
    model = MockAIProvider(responses=["Une tasse.", "Oui."], vision=True)
    model.close = AsyncMock()
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", Mock(return_value=model))
    guest = access.Identity.from_sender(access.Sender(OTHER, "876543@lid"))
    guests = whatsapp_guests.Guests(grant=role.guest_grant, requests=True, approved=(guest,))
    save_settings(
        {
            access.OWNER_CHAT: opt_in(role, photos=True, voice_notes=True),
            whatsapp_guests.SETTING: guests.model_dump_json(),
            "vc_stt_provider": "deepgram",
        }
    )
    service.apply()
    await until(
        lambda: service.listening_to_owner and Slot.PRIMARY.device().source is not previous
    )
    source = Slot.PRIMARY.device().source
    assert source.private_media and not source.groups
    return service, source, model, role


@pytest.mark.parametrize("caption", ["", "Que vois-tu ?"])
async def test_owner_follow_up_includes_the_original_image_and_caption(media_chat, caption):
    service, source, model, _ = media_chat
    source.download_private_media.return_value = jpeg()
    photo = message(caption, private_media="photo")
    await source.receive(photo)
    await source.receive(photo)
    source.download_private_media.assert_awaited_once_with(photo)
    source.send_text.assert_awaited_once_with(OWNER, "Une tasse.")
    parts = model.calls[0].messages[-1].content
    assert parts[0].text == (caption or "📷")
    assert parts[1].url.startswith("data:image/")
    await source.receive(message("D'où vient cette information ?", mid="next"))
    follow_up = model.calls[-1]
    assert [m.content for m in follow_up.messages] == [
        parts,
        "Une tasse.",
        "D'où vient cette information ?",
    ]
    assert "identify the source" in follow_up.system_prompt
    assert source.download_private_media.await_count == 1
    assert len(service._session.history) == 4


async def test_photo_survives_intervening_turns_in_the_responses_request(media_chat):
    responses = pytest.importorskip("roomkit.providers.openai.responses")
    service, source, model, _ = media_chat
    source.download_private_media.return_value = jpeg()
    await source.receive(message("Que vois-tu ?", private_media="photo"))
    for i in range(7):
        await source.receive(message(f"Question {i}", mid=f"q{i}"))
    await source.receive(message("Quel texte sur la photo ?", mid="again"))
    items = responses.responses_input(model.calls[-1].messages, provider="openai")
    original = model.calls[0].messages[0].content[1].url
    assert items[0]["content"] == [
        {"type": "input_text", "text": "Que vois-tu ?"},
        {"type": "input_image", "image_url": original},
    ]
    assert items[1] == {"role": "assistant", "content": "Une tasse."}
    assert items[-1] == {"role": "user", "content": "Quel texte sur la photo ?"}
    for i in range(4):
        await source.receive(message("Encore", mid=f"after{i}"))
    assert len(service._session.history) == 24
    assert original not in str(service._session.history)
    await source.receive(message("Et ensuite ?", mid="last"))
    assert original not in str(model.calls[-1].messages)
    assert source.download_private_media.await_count == 1


async def test_only_two_recent_photos_and_no_commit_on_failed_reply(media_chat):
    service, source, model, _ = media_chat
    source.download_private_media.return_value = jpeg()
    for caption in ("First", "Second"):
        await source.receive(message(caption, mid=caption, private_media="photo"))
    previous = list(service._session.history)
    original = source.send_text.return_value
    source.send_text.return_value = SimpleNamespace(success=False)
    await source.receive(message("Failed", mid="fail", private_media="photo"))
    assert list(service._session.history) == previous
    source.send_text.return_value = original
    await source.receive(message("Third", mid="3", private_media="photo"))
    current = model.calls[-1].messages
    assert "image unavailable" in current[0].content and "First" in current[0].content
    assert [m.content[0].text for m in current if isinstance(m.content, list)] == [
        "Second",
        "Third",
    ]
    assert "Failed" not in str(service._session.history)
    assert sum(isinstance(m.content, list) for m in service._session.history) == 2
    assert isinstance(model.calls[0].messages[0].content, list)


async def test_follow_up_from_voice_note_uses_the_prior_photo(media_chat, monkeypatch):
    _, source, model, _ = media_chat
    source.download_private_media.side_effect = [jpeg(), bytes(32000)]
    stt = SimpleNamespace(
        transcribe=AsyncMock(return_value=SimpleNamespace(text="Quel est le nom ?")),
        close=AsyncMock(),
    )
    monkeypatch.setattr(whatsapp_media, "_recognizer", lambda _: stt)
    await source.receive(message("", private_media="photo"))
    await source.receive(message("", mid="voice", private_media="voice"))
    messages = model.calls[-1].messages
    assert messages[0].content == model.calls[0].messages[0].content
    assert messages[-1].content == "Quel est le nom ?"
    assert source.download_private_media.await_count == 2


async def test_text_only_provider_gets_an_explicit_missing_photo_marker(media_chat, monkeypatch):
    _, source, _, _ = media_chat
    source.download_private_media.return_value = jpeg()
    await source.receive(message("Caption", private_media="photo"))
    text_model = MockAIProvider(responses=["Could you resend it?"], vision=False)
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", Mock(return_value=text_model))
    await source.receive(message("Read it", mid="next"))
    messages = text_model.calls[-1].messages
    assert "image unavailable" in messages[0].content and "Caption" in messages[0].content
    assert all(isinstance(m.content, str) for m in messages)
    assert messages[-1].content == "Read it"


def test_photo_target_follows_the_selected_account_and_local_endpoint(monkeypatch):
    from roomkit_assistant import chatgpt_account

    account = SimpleNamespace(id="one")
    monkeypatch.setattr(chatgpt_account, "chosen_account", lambda _: account)
    config = {"text_llm_provider": "chatgpt", "text_chatgpt_model": "example"}
    target = whatsapp_media.photo_target(config)
    account.id = "another"
    assert whatsapp_media.photo_target(config) != target
    config = {"text_llm_provider": "local", "text_local_base_url": "http://localhost:8000"}
    target = whatsapp_media.photo_target(config)
    config["text_local_base_url"] = "http://localhost:9000"
    assert whatsapp_media.photo_target(config) != target


async def test_changing_the_text_model_never_forwards_previous_images(media_chat):
    service, source, model, _ = media_chat
    source.download_private_media.return_value = jpeg()
    await source.receive(message("An earlier caption", private_media="photo"))
    save_settings({"text_openai_model": "different-model"})
    await source.receive(message("Again", mid="next"))
    earlier = model.calls[-1].messages[0].content
    assert "image unavailable" in earlier and "An earlier caption" in earlier
    assert "data:image/" not in str(service._session.history)
    assert "data:image/" not in str(model.calls[-1].messages)


async def test_owner_photo_never_reaches_guest_or_a_new_session(media_chat, monkeypatch):
    service, source, model, role = media_chat
    monkeypatch.setattr(whatsapp_guests, "text_chat_unavailable", lambda _: "")
    source.download_private_media.return_value = jpeg()
    await source.receive(message("Personal photo", private_media="photo"))
    old = service._session
    await source.receive(message("Hello", mid="guest", sender=OTHER, raw="876543@lid"))
    await next(iter(old.guests.inboxes.values())).task
    assert [m.content for m in model.calls[-1].messages] == ["Hello"]
    save_settings({access.OWNER_CHAT: opt_in(role, photos=False, voice_notes=True)})
    service.apply()
    await until(lambda: service.listening_to_owner and service._session is not old)
    assert not old.history and not service._session.history
    await service._session.source.receive(message("New chat", mid="new"))
    assert [m.content for m in model.calls[-1].messages] == ["New chat"]


async def test_owner_voice_needs_no_mention_or_quoted_reply(media_chat, monkeypatch):
    service, source, model, _ = media_chat
    pcm = bytes(32000)
    source.download_private_media.return_value = pcm
    stt = SimpleNamespace(
        transcribe=AsyncMock(return_value=SimpleNamespace(text="  Quel thé ? ")),
        close=AsyncMock(),
    )
    monkeypatch.setattr(whatsapp_media, "_recognizer", lambda _: stt)
    note = message("", sender=LID, private_media="voice")
    await source.receive(note)
    source.download_private_media.assert_awaited_once_with(note)
    frame = stt.transcribe.await_args.args[0]
    assert frame.sample_rate == 16000 and frame.channels == 1 and frame.data == pcm
    stt.close.assert_awaited_once()
    assert model.calls[0].messages[0].content == "Quel thé ?"
    assert [m.content for m in service._session.history] == ["Quel thé ?", "Une tasse."]
    source.send_text.assert_awaited_once_with(LID, "Une tasse.")


async def test_private_media_never_grants_guest_or_unverified_access(media_chat):
    service, source, model, role = media_chat
    for item in (
        message("Hello", sender=OTHER, raw="876543@lid", private_media="photo"),
        message("", sender=OTHER, raw="876543@lid", private_media="voice"),
        message("!access", sender="+14165559999", raw="9988@lid", private_media="photo"),
        message("Hello", sender=OTHER, private_media="photo"),
        message("Hello", raw="876543@lid", private_media="photo"),
        message("", is_offline=True, private_media="voice"),
        message("", is_from_me=True, private_media="voice"),
        message("", private_media="voice", poll_id="p"),
        message("", private_media="photo", callback_data="1"),
        message("", private_media="photo", group_media="voice"),
        message("Caption", private_media="voice"),
        message("Caption", private_media="unknown"),
        message("x" * 4097, private_media="photo"),
        message("", group=GROUP, private_media="voice"),
    ):
        await source.receive(item)
    assert not service.requests.pending(role.guest_grant)
    assert not service._session.guests.inboxes and not service._session.history
    assert not model.calls
    source.download_private_media.assert_not_awaited()
    source.send_text.assert_not_awaited()
    source.send_typing.assert_not_awaited()


@pytest.mark.parametrize("photos", [False, True])
async def test_disabled_kind_is_ignored_even_if_other_kind_is_active(media_chat, photos):
    service, previous, model, role = media_chat
    save_settings({access.OWNER_CHAT: opt_in(role, photos=photos, voice_notes=not photos)})
    service.apply()
    await until(
        lambda: service.listening_to_owner and Slot.PRIMARY.device().source is not previous
    )
    source = Slot.PRIMARY.device().source
    assert source.private_media
    await source.receive(message("", private_media="voice" if photos else "photo"))
    source.download_private_media.assert_not_awaited()
    source.send_typing.assert_not_awaited()
    assert not model.calls


@pytest.mark.parametrize("stage", ["download", "stt"])
async def test_media_revocation_interrupts_processing(media_chat, monkeypatch, stage):
    service, source, model, _ = media_chat

    async def download(_):
        if stage == "download":
            save_settings({access.OWNER_CHAT: "{}"})
        return bytes(32000)

    async def transcribe(_):
        save_settings({access.OWNER_CHAT: "{}"})
        return SimpleNamespace(text="Private transcript")

    stt = SimpleNamespace(transcribe=AsyncMock(side_effect=transcribe), close=AsyncMock())
    monkeypatch.setattr(whatsapp_media, "_recognizer", lambda _: stt)
    source.download_private_media.side_effect = download
    await source.receive(message("", private_media="voice"))
    assert stt.transcribe.await_count == stt.close.await_count == int(stage == "stt")
    assert not model.calls and not service._session.history
    source.send_text.assert_not_awaited()


async def test_private_media_errors_are_local_and_sanitized(media_chat, monkeypatch):
    service, source, model, _ = media_chat
    monkeypatch.setattr(whatsapp_media, "image_chat_unavailable", lambda _: "no vision")
    await source.receive(message("Test", private_media="photo"))
    assert service.status == whatsapp_media.VISION
    source.download_private_media.assert_not_awaited()
    source.download_private_media.side_effect = RuntimeError("secret data")
    await source.receive(message("", mid="two", private_media="voice"))
    assert "download" in service.status and "secret data" not in service.status
    assert not service._session.history and not model.calls
    source.send_text.assert_not_awaited()


async def test_private_photo_cannot_enter_a_group_even_with_both_options_on(media_chat):
    service, previous, model, role = media_chat
    save_settings({groups.SETTING: settings_for(role)[groups.SETTING]})
    service.apply()
    await until(
        lambda: service.listening_to_owner and Slot.PRIMARY.device().source is not previous
    )
    source = Slot.PRIMARY.device().source
    assert source.groups and source.private_media
    source.download_private_media.return_value = jpeg()
    room = service._session.groups[groups.group_key(GROUP)]
    await source.receive(
        message("Matcha ?", group=GROUP, group_media="photo", private_media="photo")
    )
    assert room.inbox.task is None
    await source.receive(message("Mon thé ?", private_media="photo"))
    await service._session.notes.task
    assert not room.history and not source.sent
    assert len(model.calls) == 1
    source.send_text.assert_awaited_once_with(OWNER, "Une tasse.")


async def test_older_provider_can_still_serve_owner_text(private):
    service, previous, _, role = private
    save_settings({access.OWNER_CHAT: opt_in(role, photos=True)})
    service.apply()
    await until(
        lambda: service.listening_to_owner and Slot.PRIMARY.device().source is not previous
    )
    assert service.status == whatsapp_media.UPDATE
    source = Slot.PRIMARY.device().source
    await source.receive(message("Salut"))
    source.send_text.assert_awaited_once_with(OWNER, "Bonjour")


async def test_provider_delivers_only_authorized_private_media_without_groups(
    tmp_path, monkeypatch
):
    storage = pytest.importorskip("roomkit_providers.whatsapp.personal.device")
    if not chat.supports_private_media(chat.source_type()):
        pytest.skip("Private media requires the updated provider")
    monkeypatch.setattr("roomkit_assistant.paths.data_dir", lambda: tmp_path)
    directory = tmp_path / Slot.PRIMARY.value
    directory.mkdir()
    (directory / "account").write_text(MATCHA)
    (directory / "device.db").touch()
    service = chat.WhatsAppChat()
    monkeypatch.setattr(chat, "chat_service", lambda: service)
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    monkeypatch.setattr(whatsapp_media, "image_chat_unavailable", lambda _: "")
    model = MockAIProvider(responses=["Une tasse."], vision=True)
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", Mock(return_value=model))
    role = verified(Slot.PRIMARY.device())
    save_settings(
        {
            "whatsapp_enabled": True,
            access.SETTING: role.model_dump_json(),
            access.OWNER_CHAT: opt_in(role, photos=True),
        }
    )

    def photo(number, raw, mid):
        return SimpleNamespace(
            sender_id=number,
            raw_jid=raw,
            chat_jid=raw,
            message_id=mid,
            is_group=False,
            is_from_me=False,
            is_offline=False,
            timestamp=123,
            poll_id=None,
            button_reply=None,
            body="",
            media_kind="photo",
            push_name="Owner",
        )

    peer = Mock(state="ready", finished=True, account=MATCHA)
    inbox = iter([photo(OTHER, "876543@lid", "other"), photo(OWNER, LID, "owner")])
    peer.read_text.side_effect = lambda: next(inbox, None)
    peer.download_private_media.return_value.poll.return_value = jpeg()
    peer.send_text.return_value.poll.return_value = ("acknowledged", "out")
    reactions = hasattr(chat.source_type(), "react_to_private")
    if reactions:
        monkeypatch.setattr("roomkit_assistant.whatsapp_activity._EYES_SECONDS", 0.01)
        peer.react_to_private.return_value.poll.return_value = ("acknowledged", "reaction")
        generate = model.generate

        async def slow(ctx):
            await until(lambda: peer.react_to_private.called)
            return await generate(ctx)

        monkeypatch.setattr(model, "generate", slow)
    peer.send_typing.return_value.poll.return_value = ("sent", None)
    peer.send_typing.return_value.typing_route = "pn"
    factory = Mock(return_value=peer)
    monkeypatch.setattr(storage, "Session", factory)
    service.start()
    try:
        await until(lambda: peer.send_text.called)
        options = factory.call_args.kwargs
        assert options["private_media"] and not options["text_groups"] and not options["self_chat"]
        assert not options["group_media"]
        peer.download_private_media.assert_called_once_with(LID, LID, "owner", "photo")
        peer.download_group_media.assert_not_called()
        assert peer.send_typing.call_args_list == [call(OWNER, True), call(OWNER, False)]
        peer.send_text.assert_called_once_with(OWNER, "Une tasse.")
        if reactions:
            await until(lambda: peer.react_to_private.call_count == 2)
            assert peer.react_to_private.call_args_list == [
                call(LID, LID, "owner", "👀"),
                call(LID, LID, "owner", ""),
            ]
            peer.react_to_self.assert_not_called()
            peer.react_to_group.assert_not_called()
    finally:
        await service.stop()
