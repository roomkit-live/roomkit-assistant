"""Two independent WhatsApp links. All devices, users and network traffic are synthetic."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PySide6.QtCore import QTimer
from roomkit.models import ProviderResult
from test_whatsapp_access import (
    GROUP,
    MATCHA,
    OTHER,
    OWNER,
    Source,
    message,
    settings_for,
    verified,
)

from roomkit_assistant import alert_delivery, phone_tools, whatsapp_replies
from roomkit_assistant import whatsapp_access as access
from roomkit_assistant import whatsapp_chat as chat
from roomkit_assistant import whatsapp_groups as groups
from roomkit_assistant.alert_channels import Channels
from roomkit_assistant.message_backends import WHATSAPP_MESSAGES, enabled_services
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.whatsapp_accounts import Slot, personal_slot
from roomkit_assistant.widgets.settings.integrations_page import IntegrationsPage


class DualSource(Source):
    def __init__(
        self, device, *, groups, live_only, self_chat, own_group_messages=False, group_media=False
    ):
        super().__init__(device, groups=groups, live_only=live_only, self_chat=False)
        assert self_chat == (device.account == OWNER[1:])
        self.send_text = AsyncMock(
            return_value=ProviderResult(success=True, provider_message_id="note")
        )


def make_device(path, number):
    device = SimpleNamespace(
        directory=path,
        account=number,
        label=f"WhatsApp · ••••{number[-4:]}",
        line_busy=False,
        source=None,
        list_groups=AsyncMock(),
        pair=Mock(),
        send_text=AsyncMock(
            return_value=ProviderResult(
                success=True, provider_message_id="sent", metadata={"status": "acknowledged"}
            )
        ),
    )

    async def unlink(*, local_only):
        device.account = device.label = None

    device.unlink = AsyncMock(side_effect=unlink)
    return device


@pytest.fixture
def devices(monkeypatch, tmp_path):
    pair = {
        Slot.PRIMARY: make_device(tmp_path / Slot.PRIMARY.value, MATCHA),
        Slot.SECOND: make_device(tmp_path / Slot.SECOND.value, OWNER[1:]),
    }
    monkeypatch.setattr(phone_tools, "linked_device", pair.__getitem__)
    monkeypatch.setattr(chat, "chat_service", Mock(return_value=chat.WhatsAppChat()))
    monkeypatch.setattr(chat, "source_type", lambda: DualSource)
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    monkeypatch.setattr(groups, "text_chat_unavailable", lambda _: "")
    return pair


def configure(devices, assistant=Slot.PRIMARY):
    if assistant is Slot.SECOND:
        devices[Slot.PRIMARY], devices[Slot.SECOND] = devices[Slot.SECOND], devices[Slot.PRIMARY]
    role = verified(assistant.device())
    personal = access.Access(account=access.account_key(assistant.other.device()), role="personal")
    settings = settings_for(role)
    settings.pop("whatsapp_enabled")
    save_settings(
        {
            "whatsapp_enabled": True,
            **assistant.store(settings),
            **assistant.other.store(
                {
                    access.SETTING: personal.model_dump_json(),
                    WHATSAPP_MESSAGES: True,
                    chat.SETTING: personal.account,
                }
            ),
        }
    )
    return role, personal


def open_page(qtbot):
    page = IntegrationsPage(load_settings())
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(1)
    page.communications.configure.click()
    return page


def test_add_personal_account_preserves_verified_owner_and_drafts(qtbot, devices):
    assistant, personal = devices.values()
    personal.label = personal.account = None
    original = settings_for(verified(assistant))
    save_settings(original)
    page = open_page(qtbot)
    ui = page.communications
    assert ui.accounts.count() == 1 and "2222" in ui.accounts.currentText()
    assert ui.add_account.text() == "Add personal account…"
    ui.add_account.click()
    assert ui.whatsapp.slot is Slot.SECOND
    assistant.pair.assert_not_called()
    personal.pair.assert_called_once()
    personal.account, personal.label = OWNER[1:], "WhatsApp · ••••0123"
    personal.pair.return_value.poll.return_value = "linked"
    ui.whatsapp._dialog.findChild(QTimer).timeout.emit()
    assert ui.accounts.currentIndex() == 1 and "0123" in ui.accounts.currentText()
    assert ui.access.personal and not ui.access.role.isEnabled()
    assert not ui.whatsapp_messages.isChecked() and not ui.whatsapp_calls.isChecked()
    assert ui.add_account.isHidden()
    ui.whatsapp_messages.click()
    ui.self_chat.toggle.click()
    ui.groups._populate({groups.group_key(GROUP): "Family"})
    assert not ui.groups.enabled.isEnabled() and ui.groups.reservation.text()
    ui.accounts.setCurrentIndex(0)
    assert ui.whatsapp.slot is Slot.PRIMARY and ui.access.access.owner
    assert ui.private_messages.isHidden() and not ui.whatsapp_messages.isChecked()
    saved = ui.get_settings()
    for key in (access.SETTING, access.NUMBER, access.ALERTS, groups.SETTING):
        assert saved[key] == original[key]
    assert saved[Slot.SECOND.key(WHATSAPP_MESSAGES)]
    assert saved[Slot.SECOND.key(chat.SETTING)] == access.account_key(personal)
    save_settings(saved)
    reopened = open_page(qtbot)
    restored = reopened.communications
    restored.accounts.setCurrentIndex(1)
    assert restored.whatsapp_messages.isChecked() and restored.self_chat.toggle.isChecked()
    assert restored.access.personal
    assistant.unlink.assert_not_called()
    assistant.send_text.assert_not_called()


@pytest.mark.parametrize("assistant", list(Slot))
async def test_contact_and_alert_routes_are_independent_in_either_order(devices, assistant):
    role, personal = configure(devices, assistant)
    bot = assistant.device()
    human = assistant.other.device()
    phone = phone_tools.PhoneTools(Mock(), load_settings(), frozenset())
    assert phone.whatsapp is human and phone.lookup
    send = phone.messages.backends["whatsapp"]
    assert send.enabled()
    await send.send(OTHER, "hello", send.enabled)
    assert human.send_text.await_args.args == (OTHER, "hello")
    bot.send_text.assert_not_awaited()
    key, label = alert_delivery.whatsapp_account()
    assert key == role.route(bot, OWNER)[1] and "2222" in label and "0123" in label
    delivery = alert_delivery.AlertDelivery(Mock(), lambda: "")
    event = SimpleNamespace(
        watch_id="w",
        stamp="s",
        skill="",
        profile_id="conversation",
        title="Test",
        reading="",
        briefing="Hello",
        links=[],
    )
    await delivery._send(Mock(), event, Channels(whatsapp=key), "")
    bot.send_text.assert_awaited_once()
    assert bot.send_text.await_args.args[0] == OWNER
    guard = bot.send_text.await_args.kwargs["can_send"]
    assert guard()
    save_settings(assistant.store({access.ALERTS: False}))
    assert not guard() and not alert_delivery.whatsapp_account()[0]
    save_settings(assistant.store({access.ALERTS: True}))
    bot.account = None
    assert not guard() and not alert_delivery.whatsapp_account()[0]
    await delivery._send(Mock(), event, Channels(whatsapp=key), "")
    human.send_text.assert_awaited_once()
    assert send.enabled()
    replacement = access.Access(account=personal.account, role="personal")
    save_settings(assistant.other.store({access.SETTING: replacement.model_dump_json()}))
    assert not send.enabled()


@pytest.mark.parametrize("assistant", list(Slot))
async def test_two_live_sources_and_unlink_only_personal(devices, assistant, monkeypatch):
    role, personal = configure(devices, assistant)
    bot, human = assistant.device(), assistant.other.device()
    monkeypatch.setattr(groups.GroupRoom, "_answer", AsyncMock(return_value="Group answer"))
    monkeypatch.setattr(whatsapp_replies, "answer", AsyncMock(return_value="Private answer"))
    service = chat.chat_service()
    group_listener = service.for_slot(assistant)
    note_listener = service.for_slot(assistant.other)
    service.start()
    try:
        await asyncio.gather(*group_listener._changes, *note_listener._changes)
        await asyncio.sleep(0)
        assert group_listener.connected and not group_listener.listening_to_self
        assert note_listener.listening_to_self
        group_message = message("Matcha ?", group=GROUP)
        await bot.source.receive(group_message)
        await human.source.receive(group_message)
        room = group_listener._session.groups[groups.group_key(GROUP)]
        await room.inbox.task
        assert bot.source.sent == [(group_message, "*Matcha · AI*\nGroup answer")]
        assert not human.source.sent
        note = message("My note", is_from_me=True)
        await bot.source.receive(note)
        await human.source.receive(note)
        human.source.send_text.assert_awaited_once_with(OWNER, "Private answer")
        bot.source.send_text.assert_not_called()
        await note_listener.unlink(personal.account)
        human.unlink.assert_awaited_once()
        bot.unlink.assert_not_called()
        assert group_listener.connected and group_listener._session.allowed()
        assert not note_listener.connected
        assert assistant.read(access.SETTING) == role.model_dump_json()
        assert assistant.other.read(access.SETTING) == access.UNASSIGNED
        assert load_settings()[assistant.key(access.NUMBER)] == OWNER
        assert personal_slot(load_settings()) is None
    finally:
        await service.stop()
    assert bot.source.done.is_set() and human.source.done.is_set()


def test_conflicting_accounts_and_group_grants_cannot_send_twice(devices):
    role, personal = configure(devices)
    grant = groups.Grants(
        account=personal.account,
        access_revision=personal.revision,
        profiles={groups.group_key(GROUP): groups.Profile()},
    )
    save_settings(Slot.SECOND.store({groups.SETTING: grant.model_dump_json()}))
    assert chat.Permissions.read(Slot.PRIMARY) is None
    assert chat.Permissions.read(Slot.SECOND).groups is None
    for bad in (
        access.Access(account=role.account, role="personal"),
        access.Access(account=personal.account, role="assistant"),
    ):
        save_settings(Slot.SECOND.store({access.SETTING: bad.model_dump_json()}))
        assert not enabled_services(load_settings(), frozenset())
        assert not alert_delivery.whatsapp_account()[0]
        assert all(chat.Permissions.read(slot) is None for slot in Slot)


def test_device_markers_are_separate_and_keep_legacy_directory(monkeypatch, tmp_path):
    pytest.importorskip("roomkit_providers.whatsapp.personal.device")
    monkeypatch.setattr("roomkit_assistant.paths.data_dir", lambda: tmp_path)
    for slot, number in zip(Slot, [MATCHA, OWNER[1:]], strict=True):
        directory = tmp_path / slot.value
        directory.mkdir()
        (directory / "device.db").touch()
        (directory / "account").write_text(number)
    assert phone_tools.whatsapp_device().directory == tmp_path / "whatsapp-personal"
    assert Slot.PRIMARY.device().account == MATCHA
    assert Slot.SECOND.device().account == OWNER[1:]
    (tmp_path / Slot.SECOND.value / "account").unlink()
    assert Slot.SECOND.device().account is None
    assert Slot.PRIMARY.device().account == MATCHA


@pytest.mark.parametrize("state", ["cancelled", "failed", "duplicate"])
def test_qr_attempt_never_replaces_existing_account(qtbot, devices, state):
    assistant, second = devices.values()
    second.label = second.account = None
    original = settings_for(verified(assistant))
    save_settings(original)
    page = open_page(qtbot)
    ui = page.communications
    ui.add_account.click()
    dialog = ui.whatsapp._dialog
    if state == "cancelled":
        dialog.reject()
        assert ui.accounts.count() == 1 and ui.whatsapp.slot is Slot.PRIMARY
    else:
        if state == "duplicate":
            second.account, second.label = assistant.account, assistant.label
            second.pair.return_value.poll.return_value = "linked"
        else:
            second.pair.return_value.poll.return_value = "failed"
        dialog.findChild(QTimer).timeout.emit()
        if state == "duplicate":
            assert ui.routing.property("tone") == "error"
            assert not ui.access.role.isEnabled() and ui.private_messages.isHidden()
            assert not ui.groups.load.isEnabled()
        else:
            assert ui.whatsapp.status.property("tone") == "error"
    second.pair.return_value.close.assert_called_once()
    assistant.unlink.assert_not_called()
    assistant.pair.assert_not_called()
    saved = ui.get_settings()
    assert saved[Slot.SECOND.key(access.SETTING)] == access.UNASSIGNED
    assert saved[access.SETTING] == original[access.SETTING]
    assert saved[groups.SETTING] == original[groups.SETTING]


async def test_unlink_first_account_keeps_second_on_reopen(qtbot, devices):
    role, _ = configure(devices, Slot.SECOND)
    page = open_page(qtbot)
    ui = page.communications
    ui.whatsapp.unlink_button.click()
    dialog = ui.whatsapp._dialog
    dialog.confirm.click()
    async with asyncio.timeout(2):
        while ui.whatsapp._dialog:
            await asyncio.sleep(0.01)
    save_settings(ui.get_settings())
    reopened = open_page(qtbot)
    remaining = reopened.communications
    assert remaining.whatsapp.slot is Slot.SECOND
    assert remaining.accounts.count() == 1 and remaining.access.access == role
    assert remaining.add_account.text() == "Add personal account…"
    assert Slot.SECOND.device().unlink.await_count == 0
    assert alert_delivery.whatsapp_account()[0] == role.route(Slot.SECOND.device(), OWNER)[1]


def test_different_personal_account_cannot_change_verified_destination(qtbot, devices):
    Slot.SECOND.device().account = OTHER[1:]
    role, _ = configure(devices)
    page = open_page(qtbot)
    ui = page.communications
    assert "0123" in ui.routing.text() and ui.routing.property("tone") == "error"
    assert alert_delivery.whatsapp_account()[0] == role.route(Slot.PRIMARY.device(), OWNER)[1]


def test_secondary_account_cannot_inherit_legacy_access():
    settings = Slot.SECOND.store({access.SETTING: "", WHATSAPP_MESSAGES: True})
    assert not enabled_services(settings, frozenset())
    assert Slot.SECOND.scoped(settings)[access.SETTING] == access.UNASSIGNED


async def test_real_provider_borrows_only_its_own_live_connection(monkeypatch, tmp_path):
    storage = pytest.importorskip("roomkit_providers.whatsapp.personal.device")
    source = chat.source_type()
    if not source:
        pytest.skip("Live-only source required")
    group_replies = callable(getattr(source, "reply_text", None))
    monkeypatch.setattr("roomkit_assistant.paths.data_dir", lambda: tmp_path)
    service = chat.WhatsAppChat()
    monkeypatch.setattr(chat, "chat_service", lambda: service)
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    sessions = {}

    def connect(directory, account, **options):
        session = Mock(state="ready", finished=True, account=account, line_busy=False)
        session.read_text.return_value = None
        sessions[directory] = (session, options)
        return session

    monkeypatch.setattr(storage, "Session", connect)
    for slot, number in zip(Slot, [MATCHA, OWNER[1:]], strict=True):
        directory = tmp_path / slot.value
        directory.mkdir()
        (directory / "device.db").touch()
        (directory / "account").write_text(number)
    role, _ = configure({slot: slot.device() for slot in Slot})
    if not group_replies:
        # The published provider can keep the verified owner's private chat open.
        owner = access.OwnerChat(grant=role.chat_grant)
        save_settings({access.OWNER_CHAT: owner.model_dump_json()})
    service.start()
    try:
        async with asyncio.timeout(2):
            while not all(service.for_slot(slot).connected for slot in Slot):
                await asyncio.sleep(0.01)
        assert len(sessions) == 2
        if not group_replies:
            assert service.for_slot(Slot.PRIMARY).problem == groups.UPDATE
        for slot in Slot:
            device = slot.device()
            assert device is service.for_slot(slot)._session.device
            session, options = sessions[device.directory]
            assert session.account == device.account and options["live_only"]
            assert options["text_groups"] is (group_replies and slot is Slot.PRIMARY)
            assert options["self_chat"] is (slot is Slot.SECOND)
        save_settings({"whatsapp_enabled": False})
        service.apply()
        await asyncio.gather(*(task for slot in Slot for task in service.for_slot(slot)._changes))
        assert not any(service.for_slot(slot).connected for slot in Slot)
    finally:
        await service.stop()
    for session, _ in sessions.values():
        session.close.assert_called_once()
        session.send_text.assert_not_called()


def test_personal_calls_use_second_number_and_stop_when_permission_changes(devices):
    configure(devices)
    save_settings(
        {"phone_enabled": True, "phone_sip_enabled": False, "phone_whatsapp_enabled_second": True}
    )
    phone = phone_tools.PhoneTools(Mock(), load_settings(), frozenset())
    assert phone._enabled("whatsapp")
    assert phone.whatsapp is Slot.SECOND.device()
    save_settings({"phone_whatsapp_enabled_second": False})
    assert not phone._enabled("whatsapp")
    assert phone.messages.backends["whatsapp"].enabled()


def test_adding_assistant_to_legacy_personal_link(qtbot, devices):
    bot, human = devices.values()
    devices[Slot.SECOND], devices[Slot.PRIMARY] = bot, human
    bot.account = bot.label = None
    save_settings({"whatsapp_enabled": True, WHATSAPP_MESSAGES: True})
    page = open_page(qtbot)
    ui = page.communications
    assert ui.add_account.text() == "Add assistant account…"
    ui.add_account.click()
    bot.account, bot.label = MATCHA, "WhatsApp · ••••2222"
    bot.pair.return_value.poll.return_value = "linked"
    ui.whatsapp._dialog.findChild(QTimer).timeout.emit()
    assert ui.access.access.role == "assistant" and not ui.access.access.owner
    assert not ui.groups.load.isEnabled()
    assert ui.access.verify.isEnabled()
    assert not ui.access.alerts.isEnabled()
    assert not ui.whatsapp_calls.isEnabled()
    save_settings(ui.get_settings())
    assert Slot.PRIMARY.raw() == "" and personal_slot() is Slot.PRIMARY
    assert Slot.PRIMARY.read(WHATSAPP_MESSAGES)
    assert not alert_delivery.whatsapp_account()[0]
    human.unlink.assert_not_called()
