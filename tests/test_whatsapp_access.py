"""No credentials, real devices, providers, language models or network calls."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from roomkit.models import InboundMessage, ProviderResult, TextContent
from roomkit.sources import SourceStatus

from roomkit_assistant import alert_delivery, phone_tools, whatsapp_replies
from roomkit_assistant import whatsapp_access as access
from roomkit_assistant import whatsapp_chat as chat
from roomkit_assistant import whatsapp_groups as groups
from roomkit_assistant.alert_channels import Channels
from roomkit_assistant.message_backends import WHATSAPP_MESSAGES, enabled_services
from roomkit_assistant.settings import load_setting, load_settings, save_settings
from roomkit_assistant.widgets.settings.integrations_page import IntegrationsPage

MATCHA = "15550002222"
OWNER = "+12025550123"
LID = "1234567890123@lid"
OTHER = "+12025550987"
GROUP = "123456789@g.us"


def message(text, sender=OWNER, raw=LID, group="", mid="in", **metadata):
    return InboundMessage(
        channel_id="whatsapp-personal",
        sender_id=sender,
        provider_message_id=mid,
        content=TextContent(body=text),
        metadata={
            "is_from_me": False,
            "is_offline": False,
            "raw_jid": raw,
            "is_group": bool(group),
            "group_jid": group,
            "chat_jid": group or raw,
            "push_name": "Owner",
            **metadata,
        },
    )


class Source:
    def __init__(
        self, device, *, groups, live_only, self_chat, own_group_messages=False, group_media=False
    ):
        assert live_only and not self_chat and not own_group_messages
        self.groups = groups
        self.status = SourceStatus.STOPPED
        self.done = asyncio.Event()
        self.send_typing = AsyncMock()
        self.react_to_group = AsyncMock()
        self.sent = []
        device.source = self

    async def start(self, receive):
        self.receive = receive
        self.status = SourceStatus.CONNECTED
        await self.done.wait()

    async def stop(self):
        self.status = SourceStatus.STOPPED
        self.done.set()

    async def download_group_media(self, original):
        raise AssertionError("Unauthorized download")

    async def reply_text(self, original, body):
        self.sent.append((original, body))
        return ProviderResult(success=True, provider_message_id="out")


@pytest.fixture
def device(tmp_path, monkeypatch):
    linked = SimpleNamespace(
        directory=tmp_path,
        account=MATCHA,
        label="WhatsApp · ••••2222",
        source=None,
        line_busy=False,
        list_groups=AsyncMock(),
        unlink=AsyncMock(),
        send_text=AsyncMock(
            return_value=ProviderResult(
                success=True, provider_message_id="sent", metadata={"status": "acknowledged"}
            )
        ),
    )
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: linked)
    monkeypatch.setattr(chat, "source_type", lambda: Source)
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    monkeypatch.setattr(groups, "text_chat_unavailable", lambda _: "")
    monkeypatch.setattr(chat, "chat_service", Mock(return_value=chat.WhatsAppChat()))
    return linked


def verified(device):
    challenge = access.OwnerCheck(chat.account_key(device))
    assert challenge.receive(message(challenge.code))
    return challenge.confirm(device)[0]


def settings_for(role, audience="owner"):
    profile = groups.Profile(
        name="Matcha", audience=audience, by_name=True, contextual=True, photos=True
    )
    return {
        "whatsapp_enabled": True,
        access.SETTING: role.model_dump_json(),
        access.NUMBER: OWNER,
        access.ALERTS: True,
        groups.SETTING: groups.Grants(
            account=role.account,
            access_revision=role.revision,
            profiles={groups.group_key(GROUP): profile},
        ).model_dump_json(),
        # Stale switches must never grant the assistant personal tools.
        chat.SETTING: role.account,
        WHATSAPP_MESSAGES: True,
        "phone_whatsapp_enabled": True,
    }


def test_one_use_private_challenge_rejects_other_routes_and_replay(device):
    check = access.OwnerCheck(chat.account_key(device))
    code = check.code
    for bad in (
        message(code, group=GROUP),
        message(code, sender="+" + MATCHA),
        message(code, is_from_me=True),
        message(code, is_offline=True),
        message(code, chat_jid=GROUP),
        message(code, is_from_me=None),
        message(code, raw="123@broadcast"),
        message(code, sender="Owner"),
        message(code, sender=OTHER, raw=OWNER[1:] + "@s.whatsapp.net"),
        message(code, poll_id="id"),
        message(code, private_media="photo"),
        message(code, group_media="photo"),
        message(code, mid=""),
        message("not " + code),
    ):
        assert not check.receive(bad)
    assert check.receive(message(code))
    assert not check.receive(message(code, sender=OTHER))
    assert not check.code
    assert not load_setting(access.SETTING)
    role, number = check.confirm(device)
    assert role.owner and number == OWNER
    assert role.owner.matches(access.Sender(OWNER, ""))
    assert role.owner.matches(access.Sender("", LID))
    assert not role.owner.matches(access.Sender(OTHER, LID))
    assert not role.owner.matches(access.Sender("", OWNER[1:] + "@lid"))
    assert all(text not in role.model_dump_json() for text in (OWNER, LID, code, MATCHA))
    with pytest.raises(ValueError):
        check.confirm(device)


def test_expiry_device_change_and_hidden_number(device):
    check = access.OwnerCheck(chat.account_key(device))
    check.expires = 0
    assert not check.receive(message(check.code))
    check = access.OwnerCheck(chat.account_key(device))
    assert check.receive(message(check.code, sender=LID))
    role, number = check.confirm(device)
    assert number == "" and role.owner.matches(access.Sender("", LID))
    assert role.route(device, "+" + LID[:-4]) == ("", "")
    check = access.OwnerCheck(chat.account_key(device))
    assert check.receive(message(check.code))
    device.account = "15550004444"
    with pytest.raises(ValueError):
        check.confirm(device)


async def test_role_verification_ui_and_revocation(qtbot, device):
    save_settings({"whatsapp_enabled": True, WHATSAPP_MESSAGES: True})
    page = IntegrationsPage(load_settings())
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(1)
    comm = page.communications
    comm.configure.click()
    ui = comm.access
    ui.role.setCurrentIndex(ui.role.findData("assistant"))
    assert not comm.whatsapp_calls.isEnabled()
    assert not comm.whatsapp_messages.isChecked() and comm.private_messages.isHidden()
    assert not comm.groups.load.isEnabled()
    assert not ui.alerts.isEnabled()
    ui.verify.click()
    dialog = ui.dialog
    async with asyncio.timeout(2):
        while not hasattr(device.source, "receive"):
            await asyncio.sleep(0.01)
    assert not device.source.groups
    assert not dialog.confirm.isEnabled()
    async with asyncio.timeout(2):
        while not dialog.check.ready:
            await asyncio.sleep(0.01)
    dialog.timer.timeout.emit()
    code = dialog.code.text()
    assert len(code) == 7 and code[3] == " "
    assert code.replace(" ", "") == dialog.check.code
    assert dialog.confirm.isHidden()
    assert "2222" in dialog.instructions.text() and not dialog.copy.isHidden()
    await device.source.receive(message(code, group=GROUP))
    assert not dialog.check.sender
    await device.source.receive(message(code))
    await asyncio.wait_for(dialog.task, 2)
    assert dialog.confirm.isEnabled() and dialog.copy.isHidden()
    assert "0123" in dialog.code.text()
    assert device.source.done.is_set()
    assert not ui.access.owner
    dialog.confirm.click()
    assert ui.access.owner and ui.alerts.isEnabled()
    assert "2222" in ui.assistant.text() and "0123" in ui.owner.text()
    assert comm.groups.load.isEnabled()
    ui.alerts.click()
    comm.groups._populate({groups.group_key(GROUP): "Family"})
    comm.groups.enabled.click()
    assert comm.groups.audience.currentData() == "owner"
    settings = page.get_settings()
    save_settings(settings)
    role = access.Access.read(load_setting(access.SETTING))
    assert role.owner and OWNER not in load_setting(access.SETTING)
    assert load_settings()[access.NUMBER] == OWNER
    assert load_setting(access.ALERTS)
    assert groups.Grants.read(settings[groups.SETTING]).access_revision == role.revision
    assert not settings[chat.SETTING] and not settings[WHATSAPP_MESSAGES]
    device.send_text.assert_not_awaited()
    ui.remove.click()
    assert not ui.access.owner and not comm.groups.load.isEnabled()
    assert page.get_settings()[groups.SETTING] == "{}"
    assert not page.get_settings()[access.NUMBER]
    assert not ui.alerts.isChecked()


async def test_only_verified_owner_before_media_context_and_reactions(device, monkeypatch):
    role = verified(device)
    save_settings(settings_for(role))
    answer = AsyncMock(return_value="Salut")
    monkeypatch.setattr(groups.GroupRoom, "_answer", answer)
    service = chat.chat_service()
    service.start()
    await asyncio.gather(*service._changes)
    await asyncio.sleep(0)
    try:
        source = device.source
        assert service.connected and not service.listening_to_self
        room = service._session.groups[groups.group_key(GROUP)]
        for bad in (
            message("Matcha", sender=OTHER, group=GROUP, mentions_self=True, group_media="photo"),
            message("Matcha", group=GROUP, is_from_me=True),
            message("Matcha"),
            message("Matcha", group="99887@g.us"),
            message(
                "Matcha", group=GROUP, sender=OTHER, raw="321@lid", is_reply_to_assistant=True
            ),
        ):
            await source.receive(bad)
        assert room.inbox.task is None and not room.history
        source.send_typing.assert_not_awaited()
        source.react_to_group.assert_not_awaited()
        answer.assert_not_awaited()
        check = access.OwnerCheck(role.account)
        task = asyncio.create_task(service.verify_owner(check))
        await asyncio.sleep(0)
        await source.receive(message(check.code))
        await asyncio.wait_for(task, 2)
        assert check.sender and device.source is source
        valid = message("Matcha ?", group=GROUP, sender=LID)
        await source.receive(valid)
        await room.inbox.task
        assert source.sent == [(valid, "*Matcha · AI*\nSalut")]

        async def revoke(*args):
            save_settings({access.SETTING: access.UNASSIGNED})
            return "blocked"

        answer.side_effect = revoke
        await source.receive(message("Matcha ?", group=GROUP, mid="next"))
        await room.inbox.task
        assert len(source.sent) == 1 and answer.await_count == 2
    finally:
        await service.stop()


async def test_dedicated_account_marks_only_accepted_group_messages_as_read(device, monkeypatch):
    save_settings(settings_for(verified(device), audience="everyone"))
    monkeypatch.setattr(groups.GroupRoom, "_answer", AsyncMock(return_value="Salut"))
    service = chat.chat_service()
    service.start()
    await asyncio.gather(*service._changes)
    await asyncio.sleep(0)
    try:
        source = device.source
        source.mark_read = AsyncMock(return_value="sent")
        room = service._session.groups[groups.group_key(GROUP)]
        await source.receive(message("Matcha ?", group=GROUP, is_offline=True))
        await source.receive(message("Photo", group=GROUP, group_media="photo"))
        assert room.inbox.task is None
        context = message("See you", sender=OTHER, raw="321@lid", group=GROUP, mid="context")
        request = message("Matcha ?", group=GROUP, mid="request")
        for accepted in (context, request):
            await source.receive(accepted)
            await room.inbox.task
        assert [args.args for args in source.mark_read.await_args_list] == [(context,), (request,)]
        assert len(source.sent) == 1
    finally:
        await service.stop()


async def test_stale_settings_and_changing_owner_never_transfer_access(device):
    settings = settings_for(verified(device), audience="everyone")
    for raw in (
        "{",
        access.UNASSIGNED,
        verified(device).model_dump_json(),
        access.Access(account=chat.account_key(device), role="assistant").model_dump_json(),
    ):
        save_settings({**settings, access.SETTING: raw})
        assert not enabled_services(load_settings(), frozenset())
        service = chat.chat_service()
        service.start()
        await asyncio.gather(*service._changes)
        assert device.source is None
        await service.stop()
    save_settings(settings)
    await chat.chat_service().unlink(chat.account_key(device))
    assert load_setting(access.SETTING) == access.UNASSIGNED
    assert not load_settings()[access.NUMBER] and not load_setting(access.ALERTS)


async def test_alerts_require_both_verified_recipient_and_specific_approval(device):
    role = verified(device)
    settings = settings_for(role)
    settings[WHATSAPP_MESSAGES] = False
    save_settings(settings)
    key, label = alert_delivery.whatsapp_account()
    assert key and key != role.account and "2222" in label and "0123" in label
    assert MATCHA not in label and OWNER not in label
    assert not enabled_services(load_settings(), frozenset())
    store = Mock()
    store.can_send.return_value = True
    delivery = alert_delivery.AlertDelivery(Mock(), lambda: "")
    event = SimpleNamespace(
        watch_id="w",
        stamp="s",
        skill="",
        profile_id="conversation",
        title="Title",
        reading="",
        briefing="Message",
        links=[],
    )
    await delivery._send(store, event, Channels(whatsapp=role.account), "")
    device.send_text.assert_not_awaited()
    await delivery._send(store, event, Channels(whatsapp=key), "")
    device.send_text.assert_awaited_once()
    assert device.send_text.await_args.args[0] == OWNER
    permitted = device.send_text.await_args.kwargs["can_send"]
    assert permitted()
    for change in (
        {access.NUMBER: "+" + MATCHA},
        {access.NUMBER: OTHER},
        {access.ALERTS: False},
        {access.SETTING: verified(device).model_dump_json()},
        {"whatsapp_enabled": False},
    ):
        save_settings({**settings, **change})
        assert not permitted()
        await delivery._send(store, event, Channels(whatsapp=key), "")
    device.send_text.assert_awaited_once()


async def test_verification_uses_live_only_source_and_releases_it_without_ai(
    tmp_path, monkeypatch
):
    storage = pytest.importorskip("roomkit_providers.whatsapp.personal.device")
    if not chat.source_type():
        pytest.skip("Live-only source required")
    monkeypatch.setattr("roomkit_assistant.paths.data_dir", lambda: tmp_path)
    directory = tmp_path / "whatsapp-personal"
    directory.mkdir()
    (directory / "device.db").touch()
    (directory / "account").write_text(MATCHA)
    peer = Mock(state="ready", finished=True, account=MATCHA)
    inbox = []
    peer.read_text.side_effect = lambda: inbox.pop(0) if inbox else None
    factory = Mock(return_value=peer)
    monkeypatch.setattr(storage, "Session", factory)
    model = Mock(side_effect=AssertionError("Unexpected AI call"))
    monkeypatch.setattr(whatsapp_replies, "create_ai_provider", model)
    service = chat.WhatsAppChat()
    monkeypatch.setattr(chat, "chat_service", lambda: service)
    check = access.OwnerCheck(chat.account_key(phone_tools.whatsapp_device()))
    task = asyncio.create_task(service.verify_owner(check))
    async with asyncio.timeout(3):
        while not check.ready:
            await asyncio.sleep(0.01)
        inbox.append(
            SimpleNamespace(
                sender_id=OWNER,
                raw_jid=LID,
                chat_jid=LID,
                is_group=False,
                is_from_me=False,
                is_offline=False,
                message_id="one",
                poll_id=None,
                button_reply=None,
                timestamp=123,
                push_name="Untrusted",
                body=check.code,
            )
        )
        await task
    assert check.sender.number == OWNER
    assert factory.call_args.kwargs["live_only"]
    assert not factory.call_args.kwargs["self_chat"]
    assert not factory.call_args.kwargs["text_groups"]
    peer.close.assert_called_once()
    model.assert_not_called()
    peer.send_text.assert_not_called()
    assert not load_setting(access.SETTING)


async def test_cancel_verification_destroys_code_and_stops_temporary_source(qtbot, device):
    page = IntegrationsPage({"whatsapp_enabled": True})
    qtbot.addWidget(page)
    comm = page.communications
    comm.configure.click()
    ui = comm.access
    ui.role.setCurrentIndex(ui.role.findData("assistant"))
    ui.verify.click()
    dialog = ui.dialog
    async with asyncio.timeout(2):
        while not dialog.check.ready:
            await asyncio.sleep(0.01)
    task = dialog.task
    challenge = dialog.check
    dialog.reject()
    await asyncio.gather(task, return_exceptions=True)
    assert device.source.done.is_set() and not ui.access.owner
    assert not challenge.code and challenge.expired
    assert not chat.chat_service()._verification


def test_dedicated_link_cannot_use_personal_tools_even_with_stale_switches(device):
    settings = settings_for(verified(device))
    settings.update(phone_enabled=True, phone_sip_enabled=False)
    save_settings(settings)
    with pytest.raises(phone_tools.PhoneSetupError):
        phone_tools.PhoneTools(Mock(), settings, frozenset())
    device.send_text.assert_not_awaited()


def test_group_wide_opt_in_never_accepts_the_assistant_itself(device):
    role = verified(device)
    profile = groups.Profile(audience="everyone")
    for sender, own in (("+" + MATCHA, False), (OWNER, True), (OTHER, None)):
        event = message("Matcha", sender=sender, group=GROUP, is_from_me=own)
        assert not profile.accepts(event, "+" + MATCHA, role.owner)
    member = message("Matcha", sender=OTHER, raw="8765@lid", group=GROUP)
    assert profile.accepts(member, "+" + MATCHA, role.owner)


def test_reassigning_personal_role_after_dedicated_requires_new_permissions(qtbot, device):
    page = IntegrationsPage(settings_for(verified(device)))
    qtbot.addWidget(page)
    comm = page.communications
    comm.configure.click()
    ui = comm.access
    ui.role.setCurrentIndex(ui.role.findData("personal"))
    updated = comm.get_settings()
    assert not updated[access.NUMBER] and not updated[access.ALERTS]
    assert updated[groups.SETTING] == "{}" and not updated[chat.SETTING]
    assert not updated["phone_whatsapp_enabled"] and not updated[WHATSAPP_MESSAGES]
    assert comm.whatsapp_messages.isEnabled()
    comm.whatsapp_messages.click()
    save_settings(comm.get_settings())
    grant, label = alert_delivery.whatsapp_account()
    assert grant and grant != chat.account_key(device) and "2222" in label
    device.account = "15550005555"
    assert not alert_delivery.whatsapp_account()[0]
    comm.whatsapp.refresh()
    assert comm.get_settings()[access.SETTING] == access.UNASSIGNED
    assert not comm.whatsapp_messages.isChecked()


@pytest.mark.parametrize("separator", ["", " ", "-", "\u00a0", "\u202f"])
def test_owner_code_preserves_leading_zeroes_and_accepts_display_format(
    device, monkeypatch, separator
):
    monkeypatch.setattr(access.secrets, "randbelow", lambda _: 1234)
    check = access.OwnerCheck(chat.account_key(device))
    assert check.code == "001234"
    typed = f"001{separator}234"
    assert check.contains_code(f"accidental paste {typed}")
    assert check.receive(message(typed))
    assert not check.receive(message(typed))
    assert check.confirm(device)[1] == OWNER


def test_short_code_limits_valid_private_guesses_across_senders(device):
    check = access.OwnerCheck(chat.account_key(device), code="123456")
    for event in (
        message("123 456", group=GROUP),
        message("wrong 123 456"),
        message("111111", is_offline=True),
        message("111111", is_from_me=True),
        message("111111", group=GROUP),
        message("111 111", raw="bad"),
        message("１２３４５６"),
    ):
        assert not check.receive(event)
    assert check.attempts_left == 5
    for i in range(5):
        assert not check.receive(message(f"00000{i}", sender=OWNER if i % 2 else OTHER))
    assert check.expired and not check.code
    assert not check.receive(message("123456"))
    with pytest.raises(ValueError):
        check.confirm(device)


async def test_retry_and_copy_after_incorrect_attempts(qtbot, device, monkeypatch):
    from roomkit_assistant.widgets.settings import whatsapp_verify as view

    clipboard = Mock()
    monkeypatch.setattr(view, "QApplication", Mock(clipboard=Mock(return_value=clipboard)))
    page = IntegrationsPage({"whatsapp_enabled": True})
    qtbot.addWidget(page)
    comm = page.communications
    comm.configure.click()
    ui = comm.access
    ui.role.setCurrentIndex(ui.role.findData("assistant"))
    ui.verify.click()
    dialog = ui.dialog
    assert not dialog.copy.isEnabled()
    async with asyncio.timeout(3):
        while not dialog.check.ready:
            await asyncio.sleep(0.01)
        dialog.timer.timeout.emit()
        first = dialog.check
        clipboard.setText.assert_not_called()
        dialog.copy.click()
        clipboard.setText.assert_called_once_with(first.code)
        wrong = "000000" if first.code != "000000" else "111111"
        for i in range(5):
            await device.source.receive(message(wrong, mid=str(i)))
        await dialog.task
        dialog.timer.timeout.emit()
        assert not dialog.retry.isHidden() and dialog.code.isHidden()
        assert not dialog.confirm.isEnabled() and not ui.access.owner
        dialog.retry.click()
        while not dialog.check.ready:
            await asyncio.sleep(0.01)
        assert dialog.check is not first and first.expired
        assert dialog.check.attempts_left == 5
        await device.source.receive(message(dialog.check.code))
        await dialog.task
    assert dialog.confirm.isEnabled()
    assert not ui.access.owner
    dialog.confirm.click()
    assert ui.access.owner and ui.number == OWNER
    device.send_text.assert_not_awaited()


def test_reading_existing_roles_does_not_request_verification_or_reset_grants(qtbot, device):
    saved = settings_for(verified(device))
    page = IntegrationsPage(saved)
    qtbot.addWidget(page)
    page.communications.configure.click()
    ui = page.communications.access
    assert ui.verify.isHidden() and not ui.dialog
    assert "2222" in ui.assistant.text() and "0123" in ui.owner.text()
    assert device.source is None
    final = page.get_settings()
    for key in (access.SETTING, access.NUMBER, access.ALERTS, groups.SETTING):
        assert final[key] == saved[key]
