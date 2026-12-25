"""Offline group discovery, native reply routing and isolation of per-room context."""

import asyncio
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from roomkit.models import InboundMessage, MediaContent, ProviderResult, TextContent
from roomkit.providers.ai.mock import MockAIProvider
from roomkit.sources import SourceStatus

from roomkit_assistant import phone_tools, whatsapp_activity, whatsapp_media
from roomkit_assistant import whatsapp_chat as chat
from roomkit_assistant import whatsapp_groups as groups
from roomkit_assistant.settings import load_setting, load_settings, save_settings
from roomkit_assistant.widgets.settings.integrations_page import IntegrationsPage
from roomkit_assistant.widgets.settings.panel import SettingsPanel

ACCOUNT = "15550002222"
FAMILY = "123-456@g.us"
TEAM = "123456789@g.us"


def entry(jid, name, community=False):
    return SimpleNamespace(jid=jid, name=name, size=7, is_community=community)


def message(mid, body, jid=FAMILY, sender="100000", **meta):
    return InboundMessage(
        channel_id="whatsapp-personal",
        sender_id=sender,
        provider_message_id=mid,
        content=TextContent(body=body),
        metadata={
            "group_jid": jid,
            "chat_jid": jid,
            "is_group": True,
            "is_from_me": False,
            "is_offline": False,
            "raw_jid": f"{sender}@lid",
            "push_name": "Private name",
            **meta,
        },
    )


class Source:
    def __init__(
        self, device, *, groups, live_only, self_chat, own_group_messages=False, group_media=False
    ):
        self.group_media = group_media
        self.own_groups = own_group_messages
        assert groups and live_only
        self.personal = self_chat
        self.status = SourceStatus.STOPPED
        self.done = asyncio.Event()
        self.sent = []

    async def download_group_media(self, original):
        raise AssertionError("Unexpected download")

    async def reply_text(self, original, body):
        self.sent.append((original, body))
        return ProviderResult(success=True, provider_message_id=f"out-{len(self.sent)}")

    async def start(self, receive):
        self.receive = receive
        self.status = SourceStatus.CONNECTED
        await self.done.wait()

    async def stop(self):
        self.done.set()


@pytest.fixture
def linked(tmp_path, monkeypatch):
    device = SimpleNamespace(
        directory=tmp_path,
        account=ACCOUNT,
        label="WhatsApp · ••••2222",
        list_groups=AsyncMock(
            return_value=[
                entry(FAMILY, "Famille"),
                entry(TEAM, "Travail"),
                entry("555@g.us", "Community", True),
                entry("123@lid", "Direct"),
            ]
        ),
    )
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    monkeypatch.setattr(chat, "source_type", lambda: Source)
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    monkeypatch.setattr(groups, "text_chat_unavailable", lambda _: "")
    return device


def grants(device, profiles):
    return groups.Grants(
        account=chat.account_key(device),
        profiles={groups.group_key(jid): profile for jid, profile in profiles.items()},
    ).model_dump_json()


@pytest.fixture
async def running(linked, monkeypatch):
    model = MockAIProvider(responses=["D’accord.", "Oui.", "Demain."])
    monkeypatch.setattr(groups, "create_ai_provider", Mock(return_value=model))
    save_settings(
        {
            "whatsapp_enabled": True,
            "system_prompt": "Secret desktop instructions",
            groups.SETTING: grants(
                linked,
                {
                    FAMILY: groups.Profile(name="Noémie", instructions="Be kind", by_name=True),
                    TEAM: groups.Profile(contextual=True, command=True, replies=False),
                },
            ),
        }
    )
    service = chat.WhatsAppChat()
    service.start()
    await asyncio.gather(*service._changes)
    await asyncio.sleep(0)
    try:
        assert service.connected, service.problem
        yield service, service._session.source, model
    finally:
        await service.stop()


async def drain(service):
    for room in service._session.groups.values():
        if room.inbox.task:
            await asyncio.wait_for(room.inbox.task, timeout=5)
        assert not room.inbox.problem


async def test_navigation_and_per_group_drafts_preserve_other_settings(qtbot, linked):
    page = IntegrationsPage(load_settings())
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(1)
    comm = page.communications
    comm.manage_contacts.click()
    comm.contacts.add.click()
    comm.contacts.rows[0].name.setText("Reception")
    comm.contacts.rows[0].number.setText("101")
    comm.contacts.back.click()
    assert not comm.configure.isVisibleTo(comm)
    comm.whatsapp_enabled.click()
    assert comm.configure.isVisibleTo(comm)
    comm.configure.click()
    assert comm.back.isVisibleTo(page) and not comm.manage_contacts.isVisibleTo(page)
    comm.views.bar.setCurrentIndex(1)
    view = comm.groups
    linked.list_groups.assert_not_awaited()
    view.load.click()
    await view._loading
    assert view.choice.count() == 2 and not view.enabled.isChecked()
    assert comm.get_settings()[groups.SETTING] == "{}"
    view.enabled.click()
    view.name.setText("Noémie")
    view.by_name.click()
    view.instructions.setPlainText("Use French.")
    view.choice.setCurrentIndex(1)
    assert not view.enabled.isChecked()
    view.enabled.click()
    view.contextual.click()
    comm.back.click()
    assert comm.contacts.serialize() == "Reception = 101"
    comm.whatsapp_enabled.click()
    assert not comm.configure.isVisibleTo(comm)
    paused = comm.get_settings()
    assert not paused["whatsapp_enabled"]
    comm.whatsapp_enabled.click()
    comm.configure.click()
    assert view.isVisibleTo(page)
    view.choice.setCurrentIndex(0)
    assert view.name.text() == "Noémie" and view.instructions.toPlainText() == "Use French."
    assert view.by_name.isChecked() and not view.contextual.isChecked()
    persisted = comm.get_settings()[groups.SETTING]
    assert persisted == paused[groups.SETTING]
    assert all(text not in persisted for text in (ACCOUNT, FAMILY, TEAM, "Famille", "Travail"))
    parsed = groups.Grants.read(persisted)
    assert parsed.profiles[groups.group_key(TEAM)].contextual
    assert not parsed.profiles[groups.group_key(FAMILY)].contextual
    view.clear.click()
    assert comm.get_settings()[groups.SETTING] == "{}"
    linked.list_groups.assert_awaited_once()


async def test_audience_is_saved_per_group_and_old_profiles_do_not_expand_access(qtbot, linked):
    raw = grants(linked, {FAMILY: groups.Profile(name="Matcha", contextual=True)})
    legacy = raw.replace('"audience":"others",', "")
    assert legacy != raw
    page = IntegrationsPage({"whatsapp_enabled": True, groups.SETTING: legacy})
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(1)
    comm = page.communications
    comm.configure.click()
    comm.views.bar.setCurrentIndex(1)
    view = comm.groups
    view.load.click()
    await view._loading
    assert view.audience.currentData() == "others"
    assert view.typing.isChecked() and view.reactions.isChecked()
    view.typing.click()
    view.reactions.click()
    view.audience.setCurrentIndex(view.audience.findData("owner"))
    assert not view.contextual.isEnabled() and not view.contextual.isChecked()
    assert "enable Name" in view.audience_hint.text()
    view.by_name.click()
    assert "Matcha, are you there?" in view.audience_hint.text()
    view.choice.setCurrentIndex(1)
    view.enabled.click()
    view.audience.setCurrentIndex(view.audience.findData("everyone"))
    assert view.contextual.isEnabled()
    view.contextual.click()
    view.choice.setCurrentIndex(0)
    assert view.audience.currentData() == "owner" and view.name.text() == "Matcha"
    comm.back.click()
    save_settings(comm.get_settings())
    saved = groups.Grants.read(load_setting(groups.SETTING)).profiles
    family = saved[groups.group_key(FAMILY)]
    assert family.audience == "owner" and family.by_name and not family.contextual
    team = saved[groups.group_key(TEAM)]
    assert team.audience == "everyone" and team.contextual
    assert team.typing and team.reactions
    assert not family.typing and not family.reactions


async def test_group_search_handles_accents_and_duplicate_names(qtbot, linked):
    linked.list_groups.return_value = [entry(f"{n}@g.us", f"Group {n}") for n in range(10)] + [
        entry(FAMILY, "Équipe"),
        entry(TEAM, "Équipe"),
    ]
    page = IntegrationsPage({"whatsapp_enabled": True})
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(1)
    page.communications.configure.click()
    page.communications.views.bar.setCurrentIndex(1)
    view = page.communications.groups
    view.load.click()
    await view._loading
    assert view.search.isVisibleTo(page)
    view.search.setText("equipe")
    assert view.choice.count() == 2
    assert view.choice.itemText(0) != view.choice.itemText(1)
    key = view.choice.currentData()
    view.enabled.click()
    view.name.setText("Noémie")
    view.search.setText("missing")
    assert not view.group.isVisibleTo(page)
    view.search.clear()
    assert view.choice.currentData() == key
    assert groups.Grants.read(view.serialize()).profiles[key].name == "Noémie"


async def test_back_aborts_pending_directory_read(qtbot, qapp, linked):
    page = IntegrationsPage({"whatsapp_enabled": True})
    qtbot.addWidget(page)
    page.show()
    page.tabs.bar.setCurrentIndex(1)
    comm = page.communications
    comm.configure.click()
    comm.views.bar.setCurrentIndex(1)
    qapp.processEvents()
    started = asyncio.Event()

    async def delayed():
        started.set()
        await asyncio.Event().wait()

    linked.list_groups.side_effect = delayed
    comm.groups.load.click()
    task = comm.groups._loading
    await asyncio.wait_for(started.wait(), timeout=2)
    comm.back.click()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2)
    assert task.cancelled() and comm.groups._loading is None
    assert comm.configure.isVisibleTo(page)


def test_search_routes_to_detail_then_returns_to_contacts(qtbot, qapp, linked):
    save_settings({"whatsapp_enabled": True})
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.activateWindow()
    panel.resize(panel.minimumSize())
    page = panel.page("integrations").communications
    for query, control in (
        ("groupes WhatsApp", page.groups.load),
        ("QR WhatsApp", page.whatsapp.button),
        ("WhatsApp calls", page.whatsapp_calls),
        ("message WhatsApp", page.whatsapp_messages),
        ("contacts", page.manage_contacts),
    ):
        panel._search.setText(query)
        panel._search_results.activate_current()
        qapp.processEvents()
        assert control.hasFocus(), query
        assert page.detail.isHidden() == (control is page.manage_contacts)
        assert panel._scrolls["integrations"].horizontalScrollBar().maximum() == 0
    linked.list_groups.assert_not_called()


async def test_refresh_after_account_change_drops_old_directory_and_permissions(qtbot, linked):
    page = IntegrationsPage(
        {"whatsapp_enabled": True, groups.SETTING: grants(linked, {FAMILY: groups.Profile()})}
    )
    qtbot.addWidget(page)
    comm = page.communications
    comm.configure.click()
    view = comm.groups
    view.load.click()
    linked.account = "15550003333"
    await asyncio.gather(view._loading, return_exceptions=True)
    assert not view.choice.count()
    assert view.serialize() == "{}"


async def test_group_typing_renewal_and_temporary_eyes_on_a_quoted_followup(running, monkeypatch):
    service, source, _ = running
    source.send_typing = AsyncMock(return_value="sent")
    source.react_to_self = AsyncMock()
    source.react_to_group = AsyncMock(
        return_value=ProviderResult(success=True, provider_message_id="ack")
    )
    monkeypatch.setattr(whatsapp_activity, "_REFRESH_SECONDS", 0.01)
    monkeypatch.setattr(whatsapp_activity, "_EYES_SECONDS", 0.01)
    # No activity for passive context, unverified quotes, other chats or media.
    await source.receive(message("passive", "Salut", TEAM, is_reply_to_assistant=True))
    await source.receive(message("other", "Coucou", quoted_message_id="unknown"))
    await source.receive(message("unlisted", "Hi", "123@g.us", mentions_self=True))
    for mime in ("image/jpeg", "audio/ogg"):
        media = MediaContent(url="https://example.test/media", mime_type=mime, caption="Noémie")
        await source.receive(
            message(mime, "", is_reply_to_assistant=True).model_copy(update={"content": media})
        )
    await drain(service)
    source.send_typing.assert_not_called()
    source.react_to_group.assert_not_called()

    prompt = message("followup", "Et demain ?", is_reply_to_assistant=True)

    async def answer(*args):
        async with asyncio.timeout(2):
            while source.send_typing.await_count < 2 or not source.react_to_group.await_count:
                await asyncio.sleep(0.005)
        return "À midi."

    async def reply(original, text):
        assert original is prompt and text == "*Noémie · AI*\nÀ midi."
        source.send_typing.assert_awaited_with(FAMILY, is_typing=False)
        source.react_to_group.assert_awaited_once_with(prompt, "👀")
        return ProviderResult(success=True, provider_message_id="out")

    monkeypatch.setattr(groups.GroupRoom, "_answer", answer)
    source.reply_text = AsyncMock(side_effect=reply)
    await source.receive(prompt)
    await drain(service)
    source.reply_text.assert_awaited_once()
    writes = source.send_typing.await_args_list
    assert len(writes) >= 3
    assert all(item == call(FAMILY, is_typing=True) for item in writes[:-1])
    assert source.react_to_group.await_args_list == [call(prompt, "👀"), call(prompt, "")]
    source.react_to_self.assert_not_called()


@pytest.mark.parametrize("accepted", [True, False])
async def test_deliberate_reaction_is_limited_to_the_original_text_and_has_a_fallback(
    running, accepted
):
    service, source, model = running
    model.responses = ["🎉\nBravo !"]
    source.send_typing = AsyncMock(side_effect=RuntimeError("transport"))
    source.react_to_group = AsyncMock(
        return_value=ProviderResult(
            success=accepted, provider_message_id="r" if accepted else None
        )
    )
    prompt = message("in", "Noémie, j’ai réussi !")
    await source.receive(prompt)
    await drain(service)
    source.react_to_group.assert_awaited_once_with(prompt, "🎉")
    expected = "Bravo !" if accepted else "🎉\nBravo !"
    assert source.sent == [(prompt, f"*Noémie · AI*\n{expected}")]
    assert not model.calls[0].tools


async def test_signals_can_be_disabled_independently_for_each_group(running, linked):
    service, _, model = running
    save_settings(
        {
            groups.SETTING: grants(
                linked,
                {
                    FAMILY: groups.Profile(typing=False),
                    TEAM: groups.Profile(reactions=False),
                },
            )
        }
    )
    service.apply()
    await asyncio.gather(*service._changes)
    await asyncio.sleep(0)
    source = service._session.source
    model.responses = ["👍\nD’accord"]
    source.send_typing = AsyncMock(return_value="sent")
    source.react_to_group = AsyncMock(
        return_value=ProviderResult(success=True, provider_message_id="r")
    )
    first = message("first", "Merci", mentions_self=True)
    second = message("second", "Merci", TEAM, mentions_self=True)
    await source.receive(first)
    await source.receive(second)
    await drain(service)
    source.react_to_group.assert_awaited_once_with(first, "👍")
    assert source.send_typing.await_args_list == [
        call(TEAM, is_typing=True),
        call(TEAM, is_typing=False),
    ]
    assert len(source.sent) == 2


async def test_permission_revoked_while_typing_blocks_generation(running):
    service, source, model = running

    async def update(group, *, is_typing):
        if is_typing:
            save_settings({"whatsapp_enabled": False})
        return "sent"

    source.send_typing = AsyncMock(side_effect=update)
    source.react_to_group = AsyncMock()
    await source.receive(message("blocked", "Noémie ?"))
    await drain(service)
    assert not model.calls and not source.sent
    source.react_to_group.assert_not_called()
    source.send_typing.assert_awaited_with(FAMILY, is_typing=False)


async def test_group_isolation_trigger_proof_and_shared_context(running):
    service, source, model = running
    assert not source.personal and not source.own_groups
    for bad in (
        message("offline", "late", is_offline=True, mentions_self=True),
        message("own", "loop", is_from_me=True, mentions_self=True),
        message("fake", "fake", mentions_self="true"),
        message("private", "Noémie?", is_group=False),
        message("different", "Noémie?", chat_jid=TEAM),
        message("unlisted", "Noémie?", "777@g.us", mentions_self=True),
        message("amb", "Where is Noémie?"),
        message("prefix", "Noémies"),
    ):
        await source.receive(bad)
    await source.receive(message("shared", "lundi", TEAM, is_reply_to_assistant=True))
    await drain(service)
    assert not model.calls and not source.sent
    first = message("mention", "@15550002222 bonjour", mentions_self=True)
    await source.receive(first)
    await source.receive(first)
    await drain(service)
    assert source.sent == [(first, "*Noémie · AI*\nD’accord.")]
    assert not model.calls[0].tools
    assert "Be kind" in model.calls[0].system_prompt
    assert all(
        secret not in str(model.calls[0])
        for secret in (
            ACCOUNT,
            FAMILY,
            "lundi",
            "Where is",
            "Secret desktop",
            "Private name",
            "@lid",
        )
    )
    second = message("command", "!ia quand ?", TEAM, sender="200000")
    await source.receive(second)
    await drain(service)
    assert source.sent[-1] == (second, "*Assistant · AI*\nOui.")
    assert "lundi" in str(model.calls[1].messages)
    assert "bonjour" not in str(model.calls[1].messages)
    assert len(model.calls[1].room.participants) == 2
    await source.receive(message("follow", "quand ?", is_reply_to_assistant=True))
    await drain(service)
    assert "D’accord." in str(model.calls[2].messages)
    assert any(m.role == "assistant" for m in model.calls[2].messages)
    assert "lundi" not in str(model.calls[2].messages)


@pytest.mark.parametrize("revoke", ["master", "group", "account"])
async def test_slow_group_does_not_block_others_and_rechecks_consent(
    running, linked, monkeypatch, revoke
):
    service, source, _ = running
    started, resume = asyncio.Event(), asyncio.Event()

    async def delayed(self, settings, event):
        if self.profile.name == "Noémie":
            started.set()
            await resume.wait()
        return "ready"

    monkeypatch.setattr(groups.GroupRoom, "_answer", delayed)
    await source.receive(message("name", "NOÉMIE, ça va ?"))
    await asyncio.wait_for(started.wait(), timeout=2)
    other = message("other", "!ia maintenant", TEAM)
    await source.receive(other)
    await service._session.groups[groups.group_key(TEAM)].inbox.task
    assert source.sent == [(other, "*Assistant · AI*\nready")]
    if revoke == "master":
        save_settings({"whatsapp_enabled": False})
    elif revoke == "group":
        save_settings({groups.SETTING: "{}"})
    else:
        linked.account = "15550003333"
    resume.set()
    await drain(service)
    assert len(source.sent) == 1
    service.apply()
    await asyncio.gather(*service._changes)
    assert not service.connected


async def test_disabled_group_does_not_restart_or_receive_from_old_source(running):
    service, source, model = running
    save_settings({groups.SETTING: "{}"})
    service.apply()
    await source.receive(message("late", "Noémie ?"))
    await asyncio.gather(*service._changes)
    assert not model.calls and not service.connected


async def test_group_context_bounded_and_history_only_records_confirmed_replies(running):
    service, source, model = running
    for i in range(25):
        await source.receive(message(str(i), f"test-{i}", TEAM))
    await drain(service)
    team = service._session.groups[groups.group_key(TEAM)]
    assert len(team.history) == 20 and team.history[0].content.body == "test-5"
    assert not model.calls
    source.reply_text = AsyncMock(return_value=ProviderResult(success=False))
    prompt = message("in", "Noémie ?")
    await source.receive(prompt)
    room = service._session.groups[groups.group_key(FAMILY)]
    await room.inbox.task
    await source.receive(prompt)
    assert "unconfirmed" in service.group_status and not room.history
    source.reply_text.assert_awaited_once()


async def test_no_implicit_activation_and_invalid_settings_fail_closed(linked, monkeypatch):
    assert load_setting("whatsapp_enabled") is False
    save_settings({"phone_whatsapp_messages_enabled": True})
    assert load_setting("whatsapp_enabled") is True
    assert load_settings()["whatsapp_enabled"] is True
    save_settings({"whatsapp_enabled": False, chat.SETTING: chat.account_key(linked)})
    service = chat.WhatsAppChat()
    factory = Mock()
    monkeypatch.setattr(chat, "source_type", factory)
    service.start()
    save_settings({"whatsapp_enabled": True, chat.SETTING: "", groups.SETTING: '{"bad": true}'})
    service.apply()
    await service.stop()
    factory.assert_not_called()
    assert (
        groups.Grants.read(
            grants(linked, {FAMILY: groups.Profile()}).replace(
                '"contextual":false', '"contextual":"true"'
            )
        )
        is None
    )


async def test_personal_account_leaves_group_messages_unread(running):
    service, source, _ = running
    source.mark_read = AsyncMock(return_value="sent")
    await source.receive(message("request", "Noémie, are you there?"))
    await source.receive(message("context", "See you at six", TEAM))
    await drain(service)
    assert len(source.sent) == 1
    source.mark_read.assert_not_awaited()


async def test_only_me_rejects_other_members_before_history_and_generation(running, linked):
    service, _, model = running
    save_settings(
        {
            groups.SETTING: grants(
                linked,
                {
                    FAMILY: groups.Profile(
                        name="Matcha",
                        audience="owner",
                        by_name=True,
                        command=True,
                        contextual=True,
                    ),
                    TEAM: groups.Profile(audience="everyone", by_name=True),
                    "777@g.us": groups.Profile(by_name=True),
                },
            )
        }
    )
    service.apply()
    await asyncio.gather(*service._changes)
    await asyncio.sleep(0)
    source = service._session.source
    assert source.own_groups and not source.personal
    me = "+" + ACCOUNT
    for text in (
        message("ambient", "private discussion"),
        message("other", "Matcha tu es là ?", mentions_self=True),
        message("quote", "follow up", is_reply_to_assistant=True),
        message("cmd", "!ia hello", push_name="Matcha"),
        message("flag", "Matcha", is_from_me=True),
        message("number", "Matcha", sender=me),
        message("badflag", "Matcha", sender=me, is_from_me="true"),
        message("old", "Matcha", sender=me, is_from_me=True, is_offline=True),
        message("notgroup", "Matcha", sender=me, is_from_me=True, is_group=False),
        message("off", "Assistant ?", "777@g.us", sender=me, is_from_me=True),
    ):
        await source.receive(text)
    room = service._session.groups[groups.group_key(FAMILY)]
    assert room.inbox.task is None and not room.history and not model.calls
    mine = message("phone", "matcha tu es là ?", sender=me, is_from_me=True)
    await source.receive(mine)
    await source.receive(mine)
    await drain(service)
    assert source.sent == [(mine, "*Matcha · AI*\nD’accord.")]
    assert "private discussion" not in str(model.calls)
    await source.receive(message("out-1", "Matcha", sender=me, is_from_me=True))
    await source.receive(message("other2", "!ia again", is_reply_to_assistant=True))
    await drain(service)
    assert len(source.sent) == 1
    for sender, own in ((me, True), ("other", False)):
        prompt = message(sender, "Assistant ?", TEAM, sender=sender, is_from_me=own)
        await source.receive(prompt)
        await drain(service)
        assert source.sent[-1][0] is prompt
    assert len(model.calls) == 3


async def test_unsupported_provider_never_widens_owner_only_to_peers(linked, monkeypatch):
    class OldSource(Source):
        def __init__(self, device, *, groups, live_only, self_chat):
            super().__init__(device, groups=groups, live_only=live_only, self_chat=self_chat)

    monkeypatch.setattr(chat, "source_type", lambda: OldSource)
    save_settings(
        {
            "whatsapp_enabled": True,
            groups.SETTING: grants(linked, {FAMILY: groups.Profile(audience="owner")}),
        }
    )
    service = chat.WhatsAppChat()
    service.start()
    try:
        await asyncio.gather(*service._changes)
        assert service.group_status == groups.UPDATE_OWN
        assert service._session is None
    finally:
        await service.stop()


@pytest.mark.parametrize(("own", "photo"), [(False, False), (True, False), (True, True)])
async def test_provider_shares_one_session_for_discovery_notes_and_quoted_replies(
    tmp_path, monkeypatch, own, photo
):
    storage = pytest.importorskip("roomkit_providers.whatsapp.personal.device")
    supports_own = chat.supports_own_groups(chat.source_type())
    supports_media = chat.supports_group_media(chat.source_type())
    if photo and not supports_media:
        pytest.skip("Media requires the updated provider")
    if own and not supports_own:
        pytest.skip("Own group messages require the updated provider")
    if not hasattr(chat.source_type(), "reply_text"):
        pytest.skip("Group replies require the updated provider")
    monkeypatch.setattr("roomkit_assistant.paths.data_dir", lambda: tmp_path)
    directory = tmp_path / "whatsapp-personal"
    directory.mkdir()
    (directory / "account").write_text(ACCOUNT)
    (directory / "device.db").touch()
    service = chat.WhatsAppChat()
    monkeypatch.setattr(chat, "chat_service", lambda: service)
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    monkeypatch.setattr(groups, "text_chat_unavailable", lambda _: "")
    monkeypatch.setattr(whatsapp_media, "image_chat_unavailable", lambda _: "")
    monkeypatch.setattr(
        groups,
        "create_ai_provider",
        lambda *a, **kw: MockAIProvider(responses=["Test"], vision=photo),
    )
    device = phone_tools.whatsapp_device()
    save_settings(
        {
            "whatsapp_enabled": True,
            chat.SETTING: chat.account_key(device),
            groups.SETTING: grants(
                device,
                {
                    FAMILY: groups.Profile(
                        audience="owner" if own else "others", by_name=True, photos=photo
                    )
                },
            ),
        }
    )
    peer = Mock(state="ready", finished=True, account=ACCOUNT)
    if photo:
        peer.download_group_media.return_value.poll.return_value = jpeg()
    peer.reply_text.return_value.poll.return_value = ("acknowledged", "out")
    peer.send_typing.return_value.poll.return_value = ("sent", None)
    peer.send_typing.return_value.typing_route = "group"
    directory_line = peer.open_line.return_value
    directory_line.state = "ready"
    directory_line.finished = True
    directory_line.account = ACCOUNT
    directory_line.groups = [(FAMILY, "Family", 7, False)]
    inbox = deque(
        [
            SimpleNamespace(
                sender_id="+" + ACCOUNT if own else "111@lid",
                raw_jid="111@lid",
                chat_jid=FAMILY,
                is_group=True,
                is_from_me=own,
                is_offline=False,
                message_id="in",
                poll_id=None,
                button_reply=None,
                timestamp=123,
                push_name="Owner",
                body="Assistant, hey",
                mentions_self=not own,
                mentioned_jids=[],
                media_kind="photo" if photo else None,
                quoted_message_id=None,
                quoted_sender_jid=None,
                is_reply_to_assistant=False,
            )
        ]
    )
    peer.read_text.side_effect = lambda: inbox.popleft() if inbox else None
    factory = Mock(return_value=peer)
    monkeypatch.setattr(storage, "Session", factory)
    service.start()
    try:
        async with asyncio.timeout(5):
            while inbox:
                await asyncio.sleep(0.01)
        await drain(service)
        assert service.listening_to_self
        assert (await phone_tools.whatsapp_device().list_groups())[0].jid == FAMILY
        factory.assert_called_once_with(
            directory,
            ACCOUNT,
            device_name="RoomKit Assistant",
            text_groups=True,
            live_only=True,
            self_chat=True,
            **({"own_group_messages": own} if supports_own else {}),
            **({"group_media": photo} if supports_media else {}),
        )
        if photo:
            peer.download_group_media.assert_called_once_with(FAMILY, "111@lid", "in", "photo")
        else:
            peer.download_group_media.assert_not_called()
        assert peer.send_typing.call_args_list == [call(FAMILY, True), call(FAMILY, False)]
        peer.reply_text.assert_called_once_with(FAMILY, "111@lid", "in", "*Assistant · AI*\nTest")
        peer.send_text.assert_not_called()
        peer.close.assert_not_called()
        directory_line.close.assert_called_once()
    finally:
        await service.stop()
    peer.close.assert_called_once()


async def test_group_attachment_settings_are_separate_and_opt_in(qtbot, linked):
    page = IntegrationsPage({"whatsapp_enabled": True})
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(1)
    comm = page.communications
    comm.configure.click()
    comm.views.bar.setCurrentIndex(1)
    view = comm.groups
    view.load.click()
    await view._loading
    view.enabled.click()
    assert not view.photos.isChecked() and not view.voice_notes.isChecked()
    view.photos.click()
    view.voice_notes.click()
    view.choice.setCurrentIndex(1)
    assert not view.photos.isChecked() and not view.voice_notes.isChecked()
    view.enabled.click()
    view.replies.click()
    assert not view.voice_notes.isEnabled()
    view.choice.setCurrentIndex(0)
    assert view.photos.isChecked() and view.voice_notes.isChecked()
    saved = groups.Grants.read(view.serialize())
    assert saved.profiles[groups.group_key(FAMILY)].photos
    assert not saved.profiles[groups.group_key(TEAM)].voice_notes


def jpeg():
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage

    image = QImage(12, 16, QImage.Format_RGB32)
    image.fill(0xFF885544)
    image.setText("Comment", "private-metadata")
    out = QBuffer()
    out.open(QIODevice.WriteOnly)
    assert image.save(out, "JPEG")
    return bytes(out.data())


@pytest.fixture
async def media_room(running, linked, monkeypatch):
    service, previous, _ = running
    assert not previous.group_media
    model = MockAIProvider(responses=["Un chat.", "Oui.", "Encore."], vision=True)
    monkeypatch.setattr(groups, "create_ai_provider", Mock(return_value=model))
    monkeypatch.setattr(whatsapp_media, "image_chat_unavailable", lambda _: "")
    profile = groups.Profile(
        name="Matcha",
        photos=True,
        voice_notes=True,
        by_name=True,
        contextual=True,
        audience="everyone",
    )
    save_settings(
        {
            "vc_stt_provider": "deepgram",
            groups.SETTING: grants(
                linked, {FAMILY: profile, TEAM: groups.Profile(contextual=True)}
            ),
        }
    )
    service.apply()
    await asyncio.gather(*service._changes)
    await asyncio.sleep(0)
    source = service._session.source
    assert source.group_media
    source.download_group_media = AsyncMock()
    return service, source, model


async def test_addressed_photo_reaches_vision_once_and_only_caption_survives(media_room):
    import base64

    from roomkit.providers.ai import AIImagePart

    service, source, model = media_room
    source.download_group_media.return_value = jpeg()
    photo = message(
        "photo",
        "Matcha, que vois-tu ?",
        sender="+" + ACCOUNT,
        is_from_me=True,
        group_media="photo",
    )
    await source.receive(photo)
    await source.receive(photo)
    await drain(service)
    source.download_group_media.assert_awaited_once_with(photo)
    assert source.sent == [(photo, "*Matcha · AI*\nUn chat.")]
    assert len(model.calls) == 1
    parts = model.calls[0].messages[-1].content
    images = [part for part in parts if isinstance(part, AIImagePart)]
    assert len(images) == 1
    assert images[0].url.startswith("data:image/jpeg;base64,")
    assert b"private-metadata" not in base64.b64decode(images[0].url.split(",")[1])
    assert "que vois-tu" in str(parts) and "Private name" not in str(model.calls[0])
    await source.receive(message("next", "Et ensuite ?", is_reply_to_assistant=True))
    await drain(service)
    assert "que vois-tu" in str(model.calls[1].messages)
    assert "data:image" not in str(model.calls[1])


async def test_voice_quote_transcribed_before_generation_then_closed(media_room, monkeypatch):
    service, source, model = media_room
    pcm = bytes(16000)
    source.download_group_media.return_value = pcm
    stt = SimpleNamespace(
        transcribe=AsyncMock(return_value=SimpleNamespace(text="  Quel jour sommes-nous ? ")),
        close=AsyncMock(),
    )
    monkeypatch.setitem(whatsapp_media.CLOUD_STT_BUILDERS, "deepgram", lambda *_: stt)
    monkeypatch.setattr(whatsapp_media, "require", lambda *_: None)
    note = message("ptt", "", group_media="voice", is_reply_to_assistant=True)
    await source.receive(note)
    await drain(service)
    source.download_group_media.assert_awaited_once_with(note)
    audio = stt.transcribe.await_args.args[0]
    assert audio.sample_rate == 16000 and audio.channels == 1 and audio.data == pcm
    assert "Quel jour sommes-nous ?" in str(model.calls[0].messages)
    stt.close.assert_awaited_once()
    assert source.sent[0][0] is note


async def test_media_never_enters_passive_context_or_bypasses_group_grants(media_room):
    service, source, model = media_room
    for item in [
        message("p", "hello", group_media="photo"),
        message("v", "", group_media="voice"),
        message("n", "", group_media="voice", mentions_self=True),
        message("fake", "Matcha, listen", group_media="voice"),
        message("team", "Matcha", TEAM, group_media="photo", mentions_self=True),
        message("off", "Matcha", group_media="photo", is_offline=True),
        message("unknown", "Matcha", group_media="file"),
        message("from", "Matcha", group_media="photo", is_from_me=True),
    ]:
        await source.receive(item)
    await drain(service)
    source.download_group_media.assert_not_called()
    assert not model.calls and not source.sent
    assert not any(room.history for room in service._session.groups.values())


async def test_revoke_during_download_does_not_reach_stt_or_model(media_room, monkeypatch):
    service, source, model = media_room
    stt = Mock()
    monkeypatch.setattr(whatsapp_media, "_recognizer", stt)

    async def revoke(_):
        save_settings({groups.SETTING: "{}"})
        return bytes(256)

    source.download_group_media.side_effect = revoke
    await source.receive(message("ptt", "", group_media="voice", is_reply_to_assistant=True))
    await drain(service)
    stt.assert_not_called()
    assert not model.calls and not source.sent


async def test_media_errors_are_private_and_never_send_a_caption_alone(media_room, monkeypatch):
    service, source, model = media_room
    room = service._session.groups[groups.group_key(FAMILY)]
    source.download_group_media.return_value = b"invalid private media"
    await source.receive(message("bad", "Matcha", group_media="photo"))
    await room.inbox.task
    assert "photo" in room.inbox.problem and "private" not in room.inbox.problem
    monkeypatch.setattr(whatsapp_media, "image_chat_unavailable", lambda _: "no vision")
    await source.receive(message("bad-model", "Matcha", group_media="photo"))
    await room.inbox.task
    assert room.inbox.problem == whatsapp_media.VISION
    assert source.download_group_media.await_count == 1
    assert not model.calls and not source.sent and not room.history


async def test_voice_note_uses_mlx_batch_even_when_microphone_previews_are_on(
    media_room, monkeypatch
):
    from roomkit_assistant import mlx_stt

    service, source, model = media_room
    save_settings({"vc_stt_provider": "mlx_audio", "vc_stt_previews": True})
    selection = Mock(return_value=("model", "python", "config"))
    monkeypatch.setattr(mlx_stt, "selection", selection)
    stt = SimpleNamespace(
        transcribe=AsyncMock(return_value=SimpleNamespace(text="Bonjour")),
        close=AsyncMock(),
    )
    monkeypatch.setattr(mlx_stt, "build", Mock(return_value=stt))
    source.download_group_media.return_value = bytes(640)
    await source.receive(message("voice", "", group_media="voice", is_reply_to_assistant=True))
    await drain(service)
    assert selection.call_args.args[0]["vc_stt_previews"] is False
    assert "Bonjour" in str(model.calls[0].messages)
    stt.close.assert_awaited_once()


async def test_failed_voice_note_never_discloses_transcriber_errors(media_room, monkeypatch):
    service, source, model = media_room
    stt = SimpleNamespace(
        transcribe=AsyncMock(side_effect=RuntimeError("private audio details")), close=AsyncMock()
    )
    monkeypatch.setattr(whatsapp_media, "_recognizer", lambda _: stt)
    source.download_group_media.return_value = bytes(640)
    await source.receive(message("voice", "", group_media="voice", is_reply_to_assistant=True))
    await service._session.groups[groups.group_key(FAMILY)].inbox.task
    stt.close.assert_awaited_once()
    assert not model.calls and not source.sent and service.group_status == whatsapp_media.SPEECH
