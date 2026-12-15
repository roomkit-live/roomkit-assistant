"""Only the approved account's new notes may reach the text model or get a reply."""

import asyncio
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from roomkit.models import InboundMessage, ProviderResult, TextContent
from roomkit.providers.ai.mock import MockAIProvider
from roomkit.sources import SourceStatus

from roomkit_assistant import phone_tools
from roomkit_assistant import whatsapp_chat as chat
from roomkit_assistant.message_backends import WHATSAPP_MESSAGES
from roomkit_assistant.settings import load_setting, load_settings, save_settings
from roomkit_assistant.widgets.settings.integrations_page import IntegrationsPage

ACCOUNT = "15550002222"
OTHER = "12025550123"


def note(mid="in", text="Salut", sender=ACCOUNT, **metadata):
    return InboundMessage(
        channel_id="whatsapp-personal",
        sender_id=f"+{sender}",
        provider_message_id=mid,
        content=TextContent(body=text),
        metadata={
            "push_name": "Owner",
            "is_from_me": True,
            "is_group": False,
            "group_jid": "",
            "is_offline": False,
            "chat_jid": "111111111111111@lid",
            **metadata,
        },
    )


class Source:
    def __init__(self, device, *, groups, live_only, self_chat):
        assert not groups and live_only and self_chat
        self.status = SourceStatus.STOPPED
        self.done = asyncio.Event()
        self.send_text = AsyncMock(
            return_value=ProviderResult(success=True, provider_message_id="out")
        )

    async def start(self, receive):
        self.receive = receive
        self.status = SourceStatus.CONNECTED
        await self.done.wait()

    async def stop(self):
        self.status = SourceStatus.STOPPED
        self.done.set()


async def until(predicate):
    async with asyncio.timeout(4):
        while not predicate():
            await asyncio.sleep(0.01)


@pytest.fixture
def linked(tmp_path, monkeypatch):
    device = SimpleNamespace(account=ACCOUNT, directory=tmp_path, label="WhatsApp · ••••2222")
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    monkeypatch.setattr(chat, "source_type", lambda: Source)
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    return device


@pytest.fixture
async def running(linked, monkeypatch):
    service = chat.WhatsAppChat()
    model = MockAIProvider(responses=["Bonjour", "Ça va"])
    factory = Mock(return_value=model)
    model.close = AsyncMock()
    monkeypatch.setattr(chat, "create_ai_provider", factory)
    save_settings(
        {
            chat.SETTING: chat.account_key(linked),
            "text_llm_provider": "openai",
            "text_openai_model": "chosen-model",
            "system_prompt": "My assistant",
        }
    )
    service.start()
    try:
        await until(lambda: service.connected)
        yield service, service._session.source, model, factory
    finally:
        await service.stop()


def test_self_chat_requires_a_separate_local_grant_and_never_follows_another_account(
    qtbot, linked
):
    save_settings({WHATSAPP_MESSAGES: True})
    page = IntegrationsPage(load_settings())
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(6)
    row = page.communications.self_chat
    assert not row.toggle.isChecked()
    assert not page.get_settings()[chat.SETTING]
    page.communications.whatsapp_messages.click()
    row.toggle.click()
    saved = page.get_settings()
    assert not saved[WHATSAPP_MESSAGES] and not saved["phone_enabled"]
    assert saved[chat.SETTING] == chat.account_key(linked)
    assert ACCOUNT not in saved[chat.SETTING]
    save_settings(saved)
    assert load_setting(chat.SETTING) == saved[chat.SETTING]
    linked.account = OTHER
    page.communications.whatsapp.refresh()
    assert not row.toggle.isChecked()
    assert not page.get_settings()[chat.SETTING]


def test_missing_or_old_provider_never_falls_back_to_an_unfiltered_session(
    qtbot, linked, monkeypatch
):
    monkeypatch.setattr(chat, "source_type", lambda: None)
    page = IntegrationsPage(load_settings())
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(6)
    row = page.communications.self_chat
    assert not row.toggle.isEnabled() and chat.UPDATE in row.status.text()
    assert not page.get_settings()[chat.SETTING]


async def test_no_account_access_until_enabled_and_no_implicit_relink(linked, monkeypatch):
    service = chat.WhatsAppChat()
    factory = Mock(return_value=Source)
    monkeypatch.setattr(chat, "source_type", factory)
    service.start()
    factory.assert_not_called()
    save_settings({chat.SETTING: chat.account_key(linked)})
    linked.account = OTHER
    service.apply()
    await until(lambda: service.problem == chat.RELINK)
    assert not service.connected and service._session is None
    await service.stop()


async def test_contacts_groups_old_messages_and_missing_proof_never_reach_the_model(running):
    _, source, model, factory = running
    for msg in (
        note(sender=OTHER, is_from_me=False),
        note(sender=OTHER),
        note(is_from_me=False),
        note(is_from_me="true"),
        note(is_group=True),
        note(group_jid="123@g.us"),
        note(is_offline=True),
        note(text="  "),
        note(mid=None),
    ):
        await source.receive(msg)
    for key in ("is_from_me", "is_offline", "is_group"):
        msg = note()
        del msg.metadata[key]
        await source.receive(msg)
    factory.assert_not_called()
    assert not model.calls
    source.send_text.assert_not_awaited()


async def test_only_self_receives_replies_with_private_context_and_no_tools(running):
    service, source, model, factory = running
    await source.receive(note())
    await source.receive(note())
    await source.receive(note(mid="out", text="Bonjour"))
    await source.receive(note(mid="third", sender=OTHER, text="Someone else's message"))
    await source.receive(note(mid="second", text="Ça va ?"))
    assert [call.args for call in source.send_text.await_args_list] == [
        (f"+{ACCOUNT}", "Bonjour"),
        (f"+{ACCOUNT}", "Ça va"),
    ]
    assert factory.call_args.args[0] == "openai"
    assert factory.call_args.args[1]["vc_openai_model"] == "chosen-model"
    assert factory.call_args.kwargs["role"] == "text"
    assert len(model.calls) == model.close.await_count == 2
    assert model.calls[0].system_prompt.startswith("My assistant")
    assert not model.calls[1].tools
    assert [(m.role, m.content) for m in model.calls[1].messages] == [
        ("user", "Salut"),
        ("assistant", "Bonjour"),
        ("user", "Ça va ?"),
    ]
    service.apply()
    await until(lambda: not service._changes)
    assert service._session.source is source


@pytest.mark.parametrize("change", ["disable", "relink", "stop"])
async def test_revocation_while_generating_blocks_the_reply(running, linked, monkeypatch, change):
    service, source, _, _ = running
    started, resume = asyncio.Event(), asyncio.Event()

    async def answer(*_):
        started.set()
        await resume.wait()
        return "private"

    monkeypatch.setattr(chat, "_answer", answer)
    turn = asyncio.create_task(source.receive(note()))
    await asyncio.wait_for(started.wait(), 2)
    if change == "disable":
        save_settings({chat.SETTING: ""})
        service.apply()
    elif change == "relink":
        linked.account = OTHER
    else:
        await service.stop()
    resume.set()
    await turn
    source.send_text.assert_not_awaited()


async def test_failures_never_leak_or_retry_and_next_turn_works(running):
    service, source, model, _ = running
    source.send_text.side_effect = [
        RuntimeError("private message"),
        ProviderResult(success=False, error="unconfirmed"),
        ProviderResult(success=True, provider_message_id="ok"),
    ]
    await source.receive(note())
    assert "private message" not in service.status
    await source.receive(note(mid="next"))
    await source.receive(note(mid="next"))
    assert "unconfirmed" in service.status
    await source.receive(note(mid="last"))
    assert source.send_text.await_count == 3
    assert len(model.calls[-1].messages) == 1
    assert "Listening" in service.status


async def test_real_python_source_shares_the_local_link_and_closes_cleanly(monkeypatch, tmp_path):
    storage = pytest.importorskip("roomkit_providers.whatsapp.personal.device")
    if chat.source_type() is None:
        pytest.skip("Self-chat requires the updated provider")
    monkeypatch.setattr("roomkit_assistant.paths.data_dir", lambda: tmp_path)
    directory = tmp_path / "whatsapp-personal"
    directory.mkdir()
    (directory / "account").write_text(ACCOUNT)
    (directory / "device.db").touch()
    service = chat.WhatsAppChat()
    monkeypatch.setattr(chat, "chat_service", lambda: service)
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    model = MockAIProvider(responses=["reply"])
    monkeypatch.setattr(chat, "create_ai_provider", Mock(return_value=model))
    save_settings({chat.SETTING: chat.account_key(phone_tools.whatsapp_device())})
    pending = Mock()
    pending.poll.return_value = ("acknowledged", "sent")
    peer = Mock(state="ready", finished=True, account=ACCOUNT)
    peer.send_text.return_value = pending
    inbox = deque(
        SimpleNamespace(
            sender_id="+" + sender,
            raw_jid="111@lid",
            chat_jid="111@lid",
            is_group=False,
            is_from_me=own,
            is_offline=False,
            message_id=mid,
            timestamp=123,
            push_name="Owner",
            body=body,
        )
        for sender, own, mid, body in [
            (OTHER, False, "other", "third party"),
            (ACCOUNT, True, "self", "note"),
            (ACCOUNT, True, "sent", "reply"),
        ]
    )
    peer.read_text.side_effect = lambda: inbox.popleft() if inbox else None
    factory = Mock(return_value=peer)
    monkeypatch.setattr(storage, "Session", factory)
    service.start()
    try:
        await until(lambda: not inbox)
        factory.assert_called_once_with(
            directory,
            ACCOUNT,
            device_name="RoomKit Assistant",
            text_groups=False,
            live_only=True,
            self_chat=True,
        )
        assert len(model.calls) == 1 and model.calls[0].messages[0].content == "note"
        peer.send_text.assert_called_once_with(f"+{ACCOUNT}", "reply")
        assert phone_tools.whatsapp_device().connect() is peer.open_line.return_value
        factory.assert_called_once()
        phone = phone_tools.PhoneTools(Mock(), {WHATSAPP_MESSAGES: True}, frozenset())
        assert phone.whatsapp is service._session.device
        contacts = peer.open_line.return_value
        contacts.state = "ready"
        contacts.finished = True
        contacts.contacts = [("Test", "+" + OTHER)]
        await phone.whatsapp.load_contacts()
        assert phone.whatsapp.contacts_loaded
        await phone.close()
        assert not phone.whatsapp.contacts_loaded and service.connected
        peer.close.assert_not_called()
        save_settings({chat.SETTING: ""})
        service.apply()
        await until(lambda: service._session is None)
        peer.close.assert_called_once()
        assert not service.connected
    finally:
        await service.stop()
