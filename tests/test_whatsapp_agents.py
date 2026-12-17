"""Profile choices stay inside the existing WhatsApp approval and conversation boundaries."""

import asyncio
from unittest.mock import Mock

import pytest
import test_whatsapp_calls
import test_whatsapp_groups
import test_whatsapp_guests
from roomkit.providers.ai.mock import MockAIProvider
from test_whatsapp_access import OTHER, message
from test_whatsapp_accounts import configure
from test_whatsapp_chat import until
from test_whatsapp_groups import FAMILY, grants
from test_whatsapp_groups import message as group_message
from test_whatsapp_guests import FIRST, SECOND, A, B, text
from test_whatsapp_owner_chat import opt_in

from roomkit_assistant import whatsapp_access as access
from roomkit_assistant import whatsapp_chat, whatsapp_memory
from roomkit_assistant import whatsapp_groups as groups
from roomkit_assistant import whatsapp_guests as guests
from roomkit_assistant.agent_profiles import AgentLibrary, AgentProfile
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.whatsapp_permissions import Permissions, usage
from roomkit_assistant.widgets.settings.panel import SettingsPanel

setup = test_whatsapp_calls.setup
live = test_whatsapp_calls.live
linked = test_whatsapp_guests.linked
family_device = test_whatsapp_groups.linked
MATCHA = AgentProfile(
    id="a" * 32,
    name="Work",
    display_name="Matcha",
    instructions="Private agenda",
    personality="Casual",
    tools=("web_search", "send_message", "read", "mcp:desktop"),
    whatsapp_instructions="Offer a tea recipe.",
    whatsapp_call_text=True,
    call_instructions="Outgoing mission",
    provider="gemini",
    model="test-live",
    voice="Aoede",
)
SECONDARY = AgentProfile(id="b" * 32, name="Mochi", personality="Custom")


def library(*agents):
    return AgentLibrary(profiles=(*AgentLibrary().profiles, *agents)).model_dump_json()


@pytest.mark.parametrize("slot", list(Slot))
def test_assignments_follow_the_slot_and_round_trip_through_profile_editor(linked, qtbot, slot):
    role, _ = configure(linked, slot)
    policy = guests.Guests(grant=role.guest_grant, approved=(FIRST, SECOND))
    save_settings(
        {
            "agent_profiles": library(MATCHA, SECONDARY),
            **slot.store(
                {access.OWNER_CHAT: opt_in(role), guests.SETTING: policy.model_dump_json()}
            ),
        }
    )
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.resize(820, 620)
    panel.show()
    panel._navigate("integrations")
    page = panel.page("integrations")
    page.tabs.bar.setCurrentIndex(6)
    comm = page.communications
    comm.reveal_search_target("communications.access.private_chat.toggle")
    owner = comm.access.private_chat
    owner.agent.choice.setCurrentIndex(owner.agent.choice.findData(MATCHA.id))
    assert not owner.name.isEnabled()
    comm.reveal_search_target("communications.guests.number")
    ui = comm.guests
    default = ui.agent.choice
    default.setCurrentIndex(default.findData(MATCHA.id))
    assert ui.permissions.agent.effective == MATCHA.id
    ui.approved.setCurrentIndex(1)
    override = ui.permissions.agent
    override.choice.setCurrentIndex(override.choice.findData(SECONDARY.id))
    override.manage.click()
    profiles = panel.page("agent_profiles")
    assert profiles._active == SECONDARY.id and profiles.editor.tabs.bar.currentIndex() == 3
    assert not profiles.catalog.rows[1].remove_button.isEnabled()
    assert not profiles.catalog.rows[2].remove_button.isEnabled()
    profiles.editor.name.setText("Renamed")
    profiles.editor.public_prompt.setPlainText("Shared only")
    profiles.return_chat.click()
    assert panel._current_page_key == "integrations" and comm.guests is ui
    assert ui.approved.currentData() == SECOND and override.choice.currentText() == "Renamed"
    assert ui.permissions.agent.key == SECONDARY.id
    assert comm.views.bar.currentIndex() == 2
    assert panel._scrolls["integrations"].horizontalScrollBar().maximum() == 0
    panel.accept()
    saved = load_settings()
    assert usage(saved)[MATCHA.id] == 2 and usage(saved)[SECONDARY.id] == 1
    selected = Permissions.read(slot)
    assert selected.owner_chat.agent_id == MATCHA.id
    assert selected.guests.chat_for(FIRST).agent_id == MATCHA.id
    assert selected.guests.chat_for(SECOND).agent_id == SECONDARY.id
    assert not selected.guests.chat_for(FIRST).incoming_calls
    assert not selected.guests.chat_for(SECOND).web_search
    assert selected.agents[SECONDARY.id].whatsapp_instructions == "Shared only"
    assert not Permissions.read(slot.other).agents


async def test_owner_and_guests_never_share_private_prompts_or_tools(setup, monkeypatch):
    monkeypatch.setattr(guests, "text_chat_unavailable", lambda _: "")
    setup.configure(agent_id=MATCHA.id)
    policy = guests.Guests(
        grant=setup.role.guest_grant,
        agent_id=MATCHA.id,
        approved=(FIRST, SECOND),
        permissions=(
            guests.GuestPermissions(guest=SECOND, agent_id=SECONDARY.id, web_search=True),
        ),
    )
    save_settings(
        {
            "agent_profiles": library(MATCHA, SECONDARY),
            guests.SETTING: policy.model_dump_json(),
            "system_prompt": "Desktop secret",
            "custom_attitudes": '[{"name":"Custom","text":"Secret preset"}]',
        }
    )
    setup.service.start()
    try:
        await until(lambda: setup.service.connected)
        source = setup.bot.source
        await source.receive(message("Owner data"))
        for who, key in ((A, FIRST), (B, SECOND)):
            await source.receive(text(who, "Hello"))
            await setup.service._session.guests.inboxes[key].task
        owner, first, second = setup.model.calls
        assert "Private agenda" in owner.system_prompt and "Matcha" in owner.system_prompt
        assert "Offer a tea recipe" in first.system_prompt and "Matcha" in first.system_prompt
        assert "Mochi" in second.system_prompt and "Offer a tea" not in second.system_prompt
        for ctx in [first, second]:
            assert not ctx.tools
            assert all(
                secret not in ctx.system_prompt
                for secret in (
                    "Private agenda",
                    "Desktop secret",
                    "Secret preset",
                    "Outgoing mission",
                )
            )
            assert [m.content for m in ctx.messages] == ["Hello"]
    finally:
        await setup.service.stop()


async def test_incoming_guest_call_uses_voice_and_stops_when_agent_changes(live):
    live.configure()
    policy = guests.Guests(
        grant=live.role.guest_grant,
        agent_id=MATCHA.id,
        approved=(FIRST,),
        permissions=(
            guests.GuestPermissions(guest=FIRST, incoming_calls=True, call_text="requested"),
        ),
    )
    save_settings({"agent_profiles": library(MATCHA), guests.SETTING: policy.model_dump_json()})
    live.service.start()
    await until(lambda: live.service.connected)
    live.offers.append((1, A.lid))
    await until(lambda: live.provider.injected_texts)
    name, settings = live.voice.call_args.args
    assert name == "gemini" and settings["voice"] == "Aoede"
    config = next(c.args for c in live.provider.calls if c.method == "connect")
    assert "Offer a tea recipe" in config["system_prompt"]
    assert "Private agenda" not in config["system_prompt"]
    assert [t["name"] for t in config["tools"]] == ["send_whatsapp_text"]
    save_settings({"agent_profiles": library(MATCHA, SECONDARY)})
    assert live.service._session.allowed()
    save_settings(
        {"agent_profiles": library(MATCHA.model_copy(update={"whatsapp_call_text": False}))}
    )
    await until(lambda: live.peer.finished)
    assert not live.service._session.guests.inboxes[FIRST].history


async def test_missing_profile_pauses_only_its_own_chat(setup, monkeypatch):
    monkeypatch.setattr(guests, "text_chat_unavailable", lambda _: "")
    setup.configure(agent_id=MATCHA.id)
    policy = guests.Guests(
        grant=setup.role.guest_grant,
        approved=(FIRST, SECOND),
        agent_id=MATCHA.id,
        permissions=(guests.GuestPermissions(guest=SECOND, agent_id=""),),
    )
    save_settings({guests.SETTING: policy.model_dump_json()})
    setup.service.start()
    try:
        await until(lambda: setup.service.connected)
        source = setup.bot.source
        await source.receive(message("Private"))
        await source.receive(text(A))
        await setup.service._session.guests.inboxes[FIRST].task
        assert not setup.model.calls
        source.send_text.assert_not_awaited()
        await source.receive(text(B))
        await setup.service._session.guests.inboxes[SECOND].task
        assert len(setup.model.calls) == 1
    finally:
        await setup.service.stop()


async def test_switch_clears_owner_memory_without_welcoming_again(setup):
    setup.configure(remember=True, agent_id=MATCHA.id)
    save_settings({"agent_profiles": library(MATCHA, SECONDARY)})
    setup.service.start()
    try:
        await until(lambda: setup.service.listening_to_owner)
        await setup.bot.source.receive(message("Private"))
        assert whatsapp_memory._path(Slot.PRIMARY).exists()
        setup.configure(remember=True, agent_id=SECONDARY.id)
        setup.service.apply()
        await asyncio.gather(*setup.service._changes)
        await until(lambda: setup.service.listening_to_owner)
        assert not whatsapp_memory._path(Slot.PRIMARY).exists()
        assert not setup.service._session.history and not setup.service.welcomes.pending
        setup.bot.source.send_text.assert_not_awaited()
    finally:
        await setup.service.stop()


async def test_welcome_only_on_first_approval_uses_public_name(linked):
    role, _ = configure(linked)
    service = whatsapp_chat.chat_service()
    service.start()
    try:
        await until(lambda: service.connected)
        sender = access.Sender.from_number(OTHER)
        guest = access.Identity.from_sender(sender)
        service.welcomes.stage(role.guest_grant, guest, sender)
        policy = guests.Guests(grant=role.guest_grant, approved=(guest,), agent_id=MATCHA.id)
        save_settings(
            {
                "agent_profiles": library(MATCHA),
                "stt_language": "en",
                guests.SETTING: policy.model_dump_json(),
            }
        )
        service.apply()
        await asyncio.gather(*service._changes)
        await until(lambda: Slot.PRIMARY.device().source.send_text.await_count == 1)
        initial = Slot.PRIMARY.device().source
        assert "Matcha" in initial.send_text.await_args.args[1]
        save_settings(
            {"agent_profiles": library(MATCHA.model_copy(update={"display_name": "New"}))}
        )
        service.apply()
        await asyncio.gather(*service._changes)
        await until(lambda: service.connected)
        assert not service.welcomes.pending
        Slot.PRIMARY.device().source.send_text.assert_not_awaited()
    finally:
        await service.stop()


async def test_group_retains_its_own_trigger_signature_and_context(family_device, monkeypatch):
    agent = groups.Profile(
        agent_id=MATCHA.id, name="Chai", by_name=True, instructions="Local group rule"
    )
    save_settings(
        {
            "whatsapp_enabled": True,
            "agent_profiles": library(MATCHA),
            groups.SETTING: grants(family_device, {FAMILY: agent}),
        }
    )
    model = MockAIProvider(responses=["Yes"])
    monkeypatch.setattr(groups, "create_ai_provider", Mock(return_value=model))
    service = whatsapp_chat.WhatsAppChat()
    service.start()
    try:
        await until(lambda: service.connected)
        source = service._session.source
        await source.receive(group_message("1", "Matcha are you there?"))
        await source.receive(group_message("2", "Chai are you there?"))
        await service._session.groups[groups.group_key(FAMILY)].inbox.task
        assert len(source.sent) == 1 and source.sent[0][1].startswith("*Chai · AI*")
        prompt = model.calls[0].system_prompt
        assert "Offer a tea recipe" in prompt and "Local group rule" in prompt
        assert "Private agenda" not in prompt and not model.calls[0].tools
    finally:
        await service.stop()
