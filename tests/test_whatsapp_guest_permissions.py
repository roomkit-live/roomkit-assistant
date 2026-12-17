"""Guest options are private to one approved sender and one assistant link."""

from unittest.mock import AsyncMock, Mock

import pytest
import test_whatsapp_calls
import test_whatsapp_guests
import test_whatsapp_voice
from roomkit.providers.ai import AIResponse
from test_whatsapp_access import LID, OTHER, OWNER, message
from test_whatsapp_accounts import configure, open_page
from test_whatsapp_chat import action, until
from test_whatsapp_groups import jpeg
from test_whatsapp_guests import FIRST, SECOND, A, B, text

from roomkit_assistant import whatsapp_access as access
from roomkit_assistant import whatsapp_calls, whatsapp_search, whatsapp_welcome
from roomkit_assistant import whatsapp_chat as chat
from roomkit_assistant import whatsapp_guests as guests
from roomkit_assistant.settings import save_settings
from roomkit_assistant.whatsapp_accounts import Slot

linked = test_whatsapp_guests.linked
setup = test_whatsapp_calls.setup
live = test_whatsapp_calls.live
scenario = test_whatsapp_voice.scenario
GuestPermissions = guests.GuestPermissions


def policy(role, *options):
    return guests.Guests(
        grant=role.guest_grant,
        name="Mochi",
        approved=(FIRST, SECOND),
        permissions=options,
    )


def test_legacy_guest_records_never_acquire_permissions(linked):
    role, _ = configure(linked, Slot.PRIMARY)
    old = policy(role).model_dump_json(exclude={"permissions"})
    restored = guests.Guests.read(old, role)
    assert restored.chat_for(FIRST) == access.PrivateChat(name="Mochi")
    assert restored.chat_for(FIRST).call_text == "off"
    grant = GuestPermissions(guest=FIRST, incoming_calls=True)
    for invalid in [
        policy(role, grant, grant),
        policy(role, grant).model_copy(update={"approved": (SECOND,)}),
        policy(role, grant.model_copy(update={"guest": FIRST.model_copy(update={"lid": None})})),
    ]:
        assert guests.Guests.read(invalid.model_dump_json(), role) is None


@pytest.mark.parametrize("slot", list(Slot))
def test_picker_does_not_transfer_rights_between_guests_or_accounts(
    qtbot, linked, slot, monkeypatch
):
    role, _ = configure(linked, slot)
    save_settings(slot.store({guests.SETTING: policy(role).model_dump_json()}))
    monkeypatch.setattr(chat, "supports_private_media", lambda _: True)
    monkeypatch.setattr(whatsapp_calls, "backend", lambda: Mock)
    monkeypatch.setattr("roomkit_assistant.whatsapp_voice.supported", lambda _: True)
    page = open_page(qtbot)
    panel = page.communications
    panel.reveal_search_target("communications.guests.number")
    ui = panel.guests
    editor = ui.permissions
    assert ui.approved.currentData() == FIRST
    assert not editor.call_text.isEnabled()
    editor.photos.click()
    editor.reply_mode.setCurrentIndex(editor.reply_mode.findData("adaptive"))
    editor.incoming_calls.click()
    assert editor.call_text.isEnabled() and editor.call_text.currentData() == "off"
    editor.call_text.setCurrentIndex(editor.call_text.findData("requested"))
    ui.approved.setCurrentIndex(1)
    assert not editor.photos.isChecked() and editor.reply_mode.currentData() == "text"
    assert not editor.incoming_calls.isChecked() and not editor.call_text.isEnabled()
    editor.web_search.click()
    editor.voice_notes.click()
    ui.approved.setCurrentIndex(0)
    assert editor.photos.isChecked() and not editor.web_search.isChecked()
    save_settings(panel.get_settings())
    saved = guests.Guests.read(slot.read(guests.SETTING), role)
    assert saved.permissions == (
        GuestPermissions(
            guest=FIRST,
            photos=True,
            reply_mode="adaptive",
            incoming_calls=True,
            call_text="requested",
        ),
        GuestPermissions(guest=SECOND, web_search=True, voice_notes=True),
    )
    assert slot.other.read(guests.SETTING) == "{}"
    reopened = open_page(qtbot)
    restored = reopened.communications
    restored.reveal_search_target("communications.guests.number")
    ui = restored.guests
    assert (
        ui.permissions.photos.isChecked() and ui.permissions.call_text.currentData() == "requested"
    )
    ui.remove.click()
    ui.number.setText(OTHER)
    ui.add.click()
    assert not ui.permissions.photos.isChecked()
    after = guests.Guests.read(ui.serialize(), role)
    assert after.permissions == saved.permissions[1:]
    assert after.chat_for(after.approved[-1]).reply_mode == "text"


async def test_new_rights_are_checked_before_download_and_before_speaking(scenario, monkeypatch):
    monkeypatch.setattr(guests, "text_chat_unavailable", lambda _: "")
    grants = policy(
        scenario.role,
        GuestPermissions(guest=FIRST, photos=True),
        GuestPermissions(guest=SECOND, voice_notes=True, reply_mode="adaptive"),
    )
    save_settings({guests.SETTING: grants.model_dump_json(), "system_prompt": "Owner secret"})
    scenario.configure()
    scenario.service.start()
    await until(lambda: scenario.service.connected)
    source = scenario.bot.source
    assert source.private_media
    for event in (
        text(A, "", private_media="voice"),
        text(B, "Hi", private_media="photo"),
        text(B, "bad caption", private_media="voice"),
        text(A, "", private_media="photo", is_offline=True),
        text(access.Sender(OTHER, B.lid), "", private_media="photo"),
        message("owner without media", private_media="photo"),
    ):
        await source.receive(event)
    source.download_private_media.assert_not_awaited()
    assert not scenario.model.calls
    inboxes = scenario.service._session.guests.inboxes
    source.download_private_media.return_value = jpeg()
    await source.receive(text(A, "/voice What is this?", mid="photo", private_media="photo"))
    await inboxes[FIRST].task
    assert isinstance(scenario.model.calls[-1].messages[-1].content, list)
    await source.receive(text(A, "More?", mid="next"))
    await inboxes[FIRST].task
    assert isinstance(scenario.model.calls[-1].messages[0].content, list)
    source.send_voice_note.assert_not_awaited()
    source.download_private_media.return_value = test_whatsapp_voice.PCM
    await source.receive(text(B, "", mid="stt", private_media="voice"))
    await inboxes[SECOND].task
    assert [m.content for m in scenario.model.calls[-1].messages] == ["Quel animal ?"]
    source.send_voice_note.assert_awaited_once()
    assert source.send_voice_note.await_args.args[0] == B.lid
    assert source.download_private_media.await_count == 2
    assert all("Owner secret" not in ctx.system_prompt for ctx in scenario.model.calls)
    assert not scenario.service._session.history


async def test_guest_media_revoked_during_download_never_reaches_a_provider(scenario, monkeypatch):
    monkeypatch.setattr(guests, "text_chat_unavailable", lambda _: "")
    scenario.configure()
    grants = policy(scenario.role, GuestPermissions(guest=FIRST, voice_notes=True))
    save_settings({guests.SETTING: grants.model_dump_json()})
    scenario.service.start()
    await until(lambda: scenario.service.connected)
    source = scenario.bot.source

    async def revoke_while_downloading(message):
        save_settings({guests.SETTING: policy(scenario.role).model_dump_json()})
        return test_whatsapp_voice.PCM

    source.download_private_media.side_effect = revoke_while_downloading
    await source.receive(text(A, "", private_media="voice"))
    inbox = scenario.service._session.guests.inboxes[FIRST]
    await inbox.task
    source.download_private_media.assert_awaited_once()
    scenario.stt.transcribe.assert_not_awaited()
    assert not scenario.model.calls and not inbox.history
    source.send_voice_note.assert_not_awaited()
    source.send_text.assert_not_awaited()


async def test_guest_photo_budget_keeps_context_separate(scenario, monkeypatch):
    monkeypatch.setattr(guests, "text_chat_unavailable", lambda _: "")
    scenario.configure()
    third = access.Sender("", "512345@lid")
    keys = (FIRST, SECOND, access.Identity.from_sender(third))
    grants = guests.Guests(
        grant=scenario.role.guest_grant,
        approved=keys,
        permissions=tuple(GuestPermissions(guest=k, photos=True) for k in keys),
    )
    save_settings({guests.SETTING: grants.model_dump_json()})
    scenario.service.start()
    await until(lambda: scenario.service.connected)
    source = scenario.bot.source
    source.download_private_media.return_value = jpeg()
    inboxes = scenario.service._session.guests.inboxes
    for sender, key in zip((A, B, third), keys, strict=True):
        await source.receive(text(sender, "Picture", private_media="photo"))
        await inboxes[key].task
        assert len(scenario.model.calls[-1].messages) == 1
    assert "image unavailable" in inboxes[FIRST].history[0].content
    for key in keys[1:]:
        assert isinstance(inboxes[key].history[0].content, list)
    await source.receive(text(A, "More?", mid="next"))
    await inboxes[FIRST].task
    assert "image unavailable" in scenario.model.calls[-1].messages[0].content


async def test_guest_web_is_per_person_and_the_only_text_tool(setup, monkeypatch):
    monkeypatch.setattr(guests, "text_chat_unavailable", lambda _: "")
    setup.configure()
    grants = policy(setup.role, GuestPermissions(guest=FIRST, web_search=True))
    save_settings({guests.SETTING: grants.model_dump_json()})
    lookup = AsyncMock(
        return_value=(
            "Public result",
            {"payload": {"kind": "answer", "sources": [{"url": "https://example.org"}]}},
        )
    )
    monkeypatch.setattr(whatsapp_search, "configured", lambda _: Mock(search_with_sources=lookup))
    setup.model.generate = AsyncMock(
        side_effect=[
            action("web_search", query="menu"),
            AIResponse(content="Menu"),
            action("web_search", query="denied"),
        ]
    )
    setup.service.start()
    try:
        await until(lambda: setup.service.connected)
        source = setup.bot.source
        source.send_rich = AsyncMock()
        for sender, key in [(A, FIRST), (B, SECOND)]:
            await source.receive(text(sender, "Menu"))
            await setup.service._session.guests.inboxes[key].task
        first, second, third = [args.args[0] for args in setup.model.generate.await_args_list]
        assert [tool.name for tool in first.tools] == ["web_search"]
        assert not second.tools and not third.tools
        lookup.assert_awaited_once_with({"query": "menu"})
        source.send_text.assert_awaited_once_with(OTHER, "Menu\nhttps://example.org")
        source.send_rich.assert_not_awaited()
    finally:
        await setup.service.stop()


@pytest.mark.parametrize("slot", list(Slot))
async def test_guest_call_has_its_own_tools_and_context_even_without_owner_opt_in(
    live, monkeypatch, slot
):
    monkeypatch.setattr(guests, "text_chat_unavailable", lambda _: "")
    live.configure(slot)
    options = GuestPermissions(guest=FIRST, incoming_calls=True, call_text="requested")
    grants = policy(live.role, options)
    save_settings(
        {
            "system_prompt": "Owner secret",
            **slot.store({access.OWNER_CHAT: "{}", guests.SETTING: grants.model_dump_json()}),
        }
    )
    live.service.start()
    service = live.service.for_slot(slot)
    await until(lambda: service.connected)
    source = live.bot.source
    await until(lambda: "authorized calls" in service.guest_status)
    for sender, key, body in [(B, SECOND, "Secret B"), (A, FIRST, "Request A")]:
        await source.receive(text(sender, body))
        await service._session.guests.inboxes[key].task
    source.send_text.reset_mock()
    live.offers.extend([(1, OWNER), (2, B.lid), (3, LID), (4, A.lid)])
    await until(lambda: live.provider.injected_texts)
    assert service.on_guest_call and "approved guest" in service.guest_status
    live.text.answer_call.assert_called_once_with(4)
    cfg = next(c.args for c in live.provider.calls if c.method == "connect")
    prompt = cfg["system_prompt"]
    assert "Mochi" in prompt and "Request A" in prompt
    assert all(t not in prompt for t in ("Owner secret", "Secret B", "verified owner", OTHER))
    assert [tool["name"] for tool in cfg["tools"]] == ["send_whatsapp_text"]
    session = next(iter(live.provider._sessions.values()))
    await live.provider.simulate_transcription(session, "My guest request", "user")
    await live.provider.simulate_tool_call(
        session, "msg", "send_whatsapp_text", {"text": "Details"}
    )
    await until(lambda: source.send_text.await_count)
    source.send_text.assert_awaited_once_with(A.lid, "Details")
    await live.provider.simulate_transcription(session, "Sent.")
    service.hangup()
    await until(lambda: service._session.call is None)
    assert not service._session.history
    assert "Details" in service._session.guests.inboxes[FIRST].history[-1].content
    assert "Details" not in service._session.guests.inboxes[SECOND].history[-1].content


async def test_guest_call_ignores_owner_tools_and_ends_on_revocation(live):
    live.configure(incoming_calls=True, web_search=True, call_text="useful")
    grants = policy(live.role, GuestPermissions(guest=SECOND, incoming_calls=True))
    save_settings({guests.SETTING: grants.model_dump_json()})
    live.service.start()
    await until(lambda: live.service.connected)
    await live.bot.source.receive(message("Private owner history"))
    live.offers.append((5, B.lid))
    await until(lambda: live.provider.injected_texts)
    cfg = next(c.args for c in live.provider.calls if c.method == "connect")
    assert not cfg["tools"]
    assert "Private owner history" not in cfg["system_prompt"]
    save_settings({guests.SETTING: policy(live.role).model_dump_json()})
    await until(lambda: live.peer.finished)
    assert all("guest" not in str(m.content) for m in live.service._session.history)
    live.service.apply()


def test_guest_introduction_lists_only_granted_capabilities(linked, monkeypatch):
    role, _ = configure(linked, Slot.PRIMARY)
    monkeypatch.setattr(whatsapp_calls, "backend", lambda: Mock)
    grants = policy(role, GuestPermissions(guest=FIRST, incoming_calls=True))
    hello = whatsapp_welcome.introduction(
        {"stt_language": "fr"}, grants.chat_for(FIRST), media=False
    )
    assert "Mochi" in hello and "Appelle-moi" in hello and "par écrit" not in hello
    plain = whatsapp_welcome.introduction(
        {"stt_language": "fr"}, grants.chat_for(SECOND), media=False
    )
    assert "Appelle-moi" not in plain and "personnel" not in plain
