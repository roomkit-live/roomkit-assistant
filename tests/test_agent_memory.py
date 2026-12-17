"""Profile limits can only reduce existing grants and never mix participant history."""

import json
from unittest.mock import Mock

import pytest
import test_whatsapp_calls
import test_whatsapp_groups
import test_whatsapp_memory
from pydantic import ValidationError
from roomkit.providers.ai.mock import MockAIProvider
from test_whatsapp_access import OWNER, message
from test_whatsapp_agents import MATCHA, SECONDARY, library
from test_whatsapp_chat import until
from test_whatsapp_groups import FAMILY, grants, jpeg
from test_whatsapp_groups import message as group_message
from test_whatsapp_guests import FIRST, SECOND, A, B, text

from roomkit_assistant import (
    agent_permissions,
    desktop_profiles,
    tool_catalog,
    whatsapp_chat,
    whatsapp_memory,
)
from roomkit_assistant import whatsapp_groups as groups
from roomkit_assistant import whatsapp_guests as guests
from roomkit_assistant.agent_profiles import AgentLibrary, AgentMemory
from roomkit_assistant.conversations import ConversationStore
from roomkit_assistant.engine import kit_config
from roomkit_assistant.settings import save_settings
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.widgets.main_window import MainWindow
from roomkit_assistant.widgets.settings.page_registry import PAGE_SPECS
from roomkit_assistant.widgets.settings.search import find_settings

setup = test_whatsapp_memory.setup
live = test_whatsapp_calls.live
family_device = test_whatsapp_groups.linked


def limited(**limits):
    return MATCHA.model_copy(update={"memory": AgentMemory(**limits)})


@pytest.mark.parametrize(
    ("query", "control"),
    [
        ("mémoire", "conversation_memory"),
        ("history", "conversation_memory"),
        ("mémoire profil", "catalog.search"),
        ("agent memory", "catalog.search"),
        ("mémoire WhatsApp", "communications.access.private_chat.toggle"),
        ("groupes WhatsApp", "communications.groups.load"),
    ],
)
def test_memory_search_disambiguates_channels(query, control):
    assert find_settings(PAGE_SPECS, query)[0].target.control == control


def test_old_profiles_keep_local_history_choices_and_no_new_grants():
    data = json.loads(library(MATCHA))
    for row in data["profiles"]:
        del row["memory"]
    assert AgentLibrary.model_validate_json(json.dumps(data)).profiles[-1] == MATCHA
    for field in ("guests", "groups", "owner", "desktop"):
        with pytest.raises(ValidationError):
            AgentMemory(**{field: "save"})
    data["profiles"][0]["memory"] = {"owner": "off"}
    with pytest.raises(ValidationError):
        AgentLibrary.model_validate_json(json.dumps(data))


@pytest.mark.parametrize("typed", [True, False])
def test_session_limits_apply_to_roomkit_and_recall_without_changing_privacy(typed):
    agent = limited(desktop="session").model_copy(update={"tools": ("recall_conversations",)})
    settings = {"conversation_memory": True}
    scoped = desktop_profiles.session_settings(settings, agent, typed=typed)
    assert not kit_config(scoped)[0]
    assert "recall_conversations" in tool_catalog.disabled_tools(scoped)
    preview = agent_permissions.desktop(settings, agent, list(agent.tools), live=not typed)
    for key in ("remember", "recall_conversations"):
        assert preview[key].state == "Off" and preview[key].target == "profile:memory"
    assert settings == {"conversation_memory": True}
    assert not desktop_profiles.session_settings(
        {"conversation_memory": False}, MATCHA, typed=typed
    )["conversation_memory"]


def test_private_continuation_keeps_context_but_never_overwrites_saved_thread(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    history = window._history
    settings = {desktop_profiles.SETTING: MATCHA.id, "agent_profiles": library(MATCHA)}
    room, _ = history.prepare(settings.copy(), typed=True)
    window._chat.add_transcription("Before", "user", True)
    history.save()
    private = {**settings, "agent_profiles": library(limited(desktop="session"))}
    assert room == history.prepare(private)[0]
    assert private["conversation_memory"] is False
    window._chat.add_transcription("Private turn", "user", True)
    history.save()
    reopened = settings.copy()
    same, context = history.prepare(reopened, typed=True)
    assert room == same and "Private turn" in context
    assert not reopened["conversation_memory"]
    history.save()
    saved = ConversationStore().get(room)
    assert "Before" in str(saved.entries) and "Private turn" not in str(saved.entries)
    history.new()
    session, _ = history.prepare({**private, "conversation_memory": True})
    window._chat.add_transcription("Temporary", "user", True)
    history.save()
    assert history.store.get(session) and ConversationStore().get(session) is None


@pytest.mark.parametrize("mode", ["session", "off"])
async def test_owner_restriction_pauses_encrypted_history_without_erasing_it(setup, mode):
    save_settings({"agent_profiles": library(MATCHA)})
    setup.configure(agent_id=MATCHA.id, remember=True)
    service = setup.service
    service.start()
    try:
        await until(lambda: service.listening_to_owner)
        await setup.bot.source.receive(message("Saved"))
        path = whatsapp_memory._path(Slot.PRIMARY)
        original = path.read_bytes()
        await service.stop()
        save_settings({"agent_profiles": library(limited(owner=mode))})
        service.start()
        await until(lambda: service.listening_to_owner)
        await setup.bot.source.receive(message("Temporary", mid="one"))
        assert len(setup.model.calls[-1].messages) == 1
        await setup.bot.source.receive(message("Next", mid="two"))
        assert len(setup.model.calls[-1].messages) == (3 if mode == "session" else 1)
        await service.stop()
        assert path.read_bytes() == original
        save_settings({"agent_profiles": library(MATCHA)})
        service.start()
        await until(lambda: service.listening_to_owner)
        await setup.bot.source.receive(message("Again", mid="three"))
        assert [m.content for m in setup.model.calls[-1].messages] == [
            "Saved",
            "Private answer",
            "Again",
        ]
    finally:
        await service.stop()


async def test_no_history_across_text_and_incoming_calls(live):
    save_settings({"agent_profiles": library(limited(owner="off"))})
    live.configure(agent_id=MATCHA.id, remember=True, photos=True, incoming_calls=True)
    live.service.start()
    await until(lambda: live.service.listening_to_owner)
    live.bot.source.download_private_media.return_value = jpeg()
    await live.bot.source.receive(message("Before the call", private_media="photo"))
    assert isinstance(live.model.calls[-1].messages[0].content, list)
    assert not live.service._session.history
    live.offers.append((1, OWNER))
    await until(lambda: live.provider.injected_texts)
    request = next(c.args for c in live.provider.calls if c.method == "connect")
    assert "Before the call" not in request["system_prompt"]
    session = next(iter(live.provider._sessions.values()))
    await live.provider.simulate_transcription(session, "During the call", "user")
    await live.provider.simulate_transcription(session, "Understood.")
    live.peer.state = "ended"
    await until(lambda: live.service._session.call is None)
    await live.bot.source.receive(message("After the call", mid="two"))
    assert [m.content for m in live.model.calls[-1].messages] == ["After the call"]
    assert not whatsapp_memory._path(Slot.PRIMARY).exists()


async def test_each_guest_uses_their_effective_agent_limit(setup, monkeypatch):
    monkeypatch.setattr(guests, "text_chat_unavailable", lambda _: "")
    setup.configure(agent_id=MATCHA.id)
    policy = guests.Guests(
        grant=setup.role.guest_grant,
        agent_id=MATCHA.id,
        approved=(FIRST, SECOND),
        permissions=(guests.GuestPermissions(guest=SECOND, agent_id=SECONDARY.id),),
    )
    save_settings(
        {
            "agent_profiles": library(limited(guests="off"), SECONDARY),
            guests.SETTING: policy.model_dump_json(),
        }
    )
    setup.service.start()
    try:
        await until(lambda: setup.service.connected)
        source = setup.bot.source
        await source.receive(message("Owner only"))
        for key, sender, body in ((FIRST, A, "First"), (SECOND, B, "Second")):
            for turn in ("one", "two"):
                await source.receive(text(sender, body + turn, mid=body + turn))
                await setup.service._session.guests.inboxes[key].task
        turns = [[m.content for m in ctx.messages] for ctx in setup.model.calls]
        assert turns[2] == ["Firsttwo"]
        assert turns[4] == ["Secondone", "Private answer", "Secondtwo"]
        assert len(setup.service._session.history) == 2
    finally:
        await setup.service.stop()


@pytest.mark.parametrize(
    ("mode", "contextual", "other", "prior"),
    [
        ("inherit", True, True, True),
        ("inherit", False, False, True),
        ("replies", True, False, True),
        ("off", True, False, False),
    ],
)
async def test_group_context_requires_both_local_and_profile_permission(
    family_device, monkeypatch, mode, contextual, other, prior
):
    group = groups.Profile(agent_id=MATCHA.id, name="Chai", by_name=True, contextual=contextual)
    save_settings(
        {
            "whatsapp_enabled": True,
            "agent_profiles": library(limited(groups=mode)),
            groups.SETTING: grants(family_device, {FAMILY: group}),
        }
    )
    model = MockAIProvider(responses=["Yes"])
    monkeypatch.setattr(groups, "create_ai_provider", Mock(return_value=model))
    service = whatsapp_chat.WhatsAppChat()
    service.start()
    try:
        await until(lambda: service.connected)
        source = service._session.source
        await source.receive(group_message("1", "Unaddressed"))
        for mid, body in [("2", "Chai earlier"), ("3", "Chai current")]:
            await source.receive(group_message(mid, body))
            await service._session.groups[groups.group_key(FAMILY)].inbox.task
        assert len(model.calls) == 2
        prompt = str(model.calls[-1].messages)
        assert "current" in prompt
        assert ("Unaddressed" in prompt) == other
        assert ("earlier" in prompt) == prior
    finally:
        await service.stop()
