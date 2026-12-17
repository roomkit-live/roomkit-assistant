"""Desktop agents follow the thread. The call agent remains a separate choice."""

import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_engine_text import SETTINGS, TestProvider
from test_engine_text import setup_text as setup_text

from roomkit_assistant import desktop_profiles, memory, tool_catalog
from roomkit_assistant.acp_agents import _ProjectDelegation
from roomkit_assistant.agent_profiles import CONVERSATION, AgentLibrary, AgentProfile
from roomkit_assistant.conversations import Conversation, ConversationStore
from roomkit_assistant.desktop_profiles import SETTING, session_settings
from roomkit_assistant.engine import Engine
from roomkit_assistant.phone_profiles import PhoneProfile
from roomkit_assistant.phone_tools import PhoneTools
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.widgets.main_window import MainWindow
from roomkit_assistant.widgets.settings.panel import SettingsPanel

AGENT = AgentProfile(id="a" * 32, name="Travel", call_instructions="Call the hotel.")


def library(agent=AGENT):
    return AgentLibrary(profiles=(*AgentLibrary().profiles, agent)).model_dump_json()


def test_older_profiles_have_no_desktop_grants_and_missing_never_uses_defaults():
    old = json.loads(library())
    for profile in old["profiles"]:
        for field in ("display_name", "personality", "instructions", "tools"):
            del profile[field]
    settings = {"agent_profiles": json.dumps(old)}
    assert desktop_profiles.selected(settings) is None
    assert desktop_profiles.selected({**settings, SETTING: AGENT.id}) == AGENT
    with pytest.raises(ValueError, match="unavailable"):
        desktop_profiles.selected({**settings, SETTING: "f" * 32})
    with pytest.raises(ValueError):
        desktop_profiles.selected({SETTING: AGENT.id, "agent_profiles": "corrupt"})


async def test_typed_turns_reuse_the_custom_prompt_without_call_instructions(setup_text):
    agent = AGENT.model_copy(
        update={
            "display_name": "Matcha",
            "instructions": "Plan an itinerary.",
            "personality": "Casual",
        }
    )
    settings = {**SETTINGS, SETTING: agent.id, "agent_profiles": library(agent)}
    provider = TestProvider()
    engine = setup_text(provider)
    await engine.start(settings, text="Salut", conversation_id="thread")
    await engine.start(settings, text="Et demain ?", conversation_id="thread")
    assert not provider.closed
    assert len(provider.contexts) == 2
    prompt = provider.contexts[-1].system_prompt
    assert (
        "Matcha" in prompt and "Plan an itinerary." in prompt and "casual and friendly" in prompt
    )
    assert agent.call_instructions not in prompt
    assert SETTINGS["system_prompt"] not in prompt
    assert settings["system_prompt"] == SETTINGS["system_prompt"]
    assert json.loads(await engine._dispatch_tool_call("get_current_time", {}))["error"]


async def test_revoke_tool_between_turns_rebuilds_session(setup_text, monkeypatch):
    provider = TestProvider()
    engine = setup_text(provider)
    monkeypatch.setattr(
        engine, "_load_conversation_tools", Engine._load_conversation_tools.__get__(engine)
    )
    agent = AGENT.model_copy(update={"tools": ("get_current_time",)})
    settings = {**SETTINGS, SETTING: agent.id, "agent_profiles": library(agent)}
    await engine.start(settings, text="Time?", conversation_id="same")
    assert "Unknown tool" not in await engine._dispatch_tool_call("get_current_time", {})
    updated = TestProvider()
    monkeypatch.setattr(
        "roomkit_assistant.engine_text.create_ai_provider", lambda *a, **kw: updated
    )
    await engine.start(
        {**settings, "agent_profiles": library()}, text="Time again?", conversation_id="same"
    )
    assert provider.closed and len(updated.contexts) == 1
    assert not engine._toolset.all
    assert "Unknown tool" in await engine._dispatch_tool_call("get_current_time", {})


async def test_live_voice_does_not_replace_outgoing_call_settings(setup_text):
    agent = AGENT.model_copy(
        update={
            "provider": "gemini",
            "voice": "Aoede",
            "model": "live-test",
            "instructions": "Travel tips",
        }
    )
    settings = {
        SETTING: agent.id,
        "agent_profiles": library(agent),
        "conversation_mode": "voice_channel",
        "provider": "openai",
        "voice": "old",
    }
    engine = setup_text(TestProvider())
    engine._start_realtime = AsyncMock()
    await engine.start(settings, conversation_id="thread")
    live = engine._start_realtime.await_args.args[0]
    assert live["voice"] == "Aoede" and live["provider"] == "gemini"
    assert live["vc_agent_name"] == "Travel" and live["vc_agent_role"] == "Travel tips"
    calls = SimpleNamespace(engine=engine, profile=PhoneProfile())
    outgoing = PhoneTools._voice_settings(calls)
    assert outgoing["provider"] == "openai" and outgoing["voice"] == "old"
    assert outgoing["conversation_mode"] == "voice_channel" and "model" not in outgoing
    assert engine._session_settings["voice"] == "Aoede"
    assert session_settings(settings, agent, typed=True)["provider"] == "openai"


def test_narrow_integrations_and_gate_context_before_initializing_any_service(tmp_path):
    project = {"agent": "codex", "name": "Demo", "folder": str(tmp_path)}
    cli = {"id": "local", "command": "example", "name": "Local"}
    mcp = {"id": "places", "name": "Places", "url": "https://example.org", "token": "secret"}
    settings = {
        "disabled_tools": '["get_current_date", "web_fetch"]',
        "phone_enabled": True,
        "vc_background": True,
        "desktop_context_enabled": True,
        "cli_tools": json.dumps([cli, {**cli, "id": "other"}]),
        "mcp_servers": json.dumps([mcp, {**mcp, "id": "blocked", "enabled": False}]),
        "acp_projects": json.dumps([project]),
        "enabled_skills": '["guides", "private"]',
    }
    empty = session_settings(settings, AGENT, typed=True)
    assert tool_catalog.disabled_tools(empty) >= tool_catalog.APP_TOOL_NAMES
    assert not empty["vc_background"]
    assert not empty["phone_enabled"] and not empty["desktop_context_enabled"]
    for key in ("cli_tools", "mcp_servers", "acp_projects", "enabled_skills"):
        assert json.loads(empty[key]) == []
    acp = next(i.key for i in desktop_profiles.integrations(settings) if i.group == "ACP projects")
    agent = AGENT.model_copy(
        update={
            "tools": (
                "cli:local",
                "mcp:places",
                "mcp:blocked",
                "skill:guides",
                acp,
                "web_fetch",
                "get_current_time",
                "get_current_date",
                "get_date_info",
            )
        }
    )
    scoped = session_settings(settings, agent, typed=False)
    assert json.loads(scoped["cli_tools"]) == [cli]
    assert json.loads(scoped["mcp_servers"]) == [mcp]
    assert json.loads(scoped["acp_projects"]) == [project]
    assert json.loads(scoped["enabled_skills"]) == ["guides"]
    off = tool_catalog.disabled_tools(scoped)
    assert {"web_fetch", "get_current_date", "get_date_info"} <= off
    assert "get_current_time" not in off and "coding_task_models" not in off
    assert "secret" not in library(agent) and str(tmp_path) not in library(agent)
    settings["cli_tools"] = json.dumps([cli, cli])
    assert json.loads(session_settings(settings, agent, typed=True)["cli_tools"]) == []
    assert settings["desktop_context_enabled"] and settings["phone_enabled"]


async def test_tools_are_checked_when_declared_and_when_called(setup_text):
    engine = setup_text(TestProvider())
    agent = AGENT.model_copy(update={"tools": ("get_current_time", "get_current_date")})
    scoped = session_settings(SETTINGS, agent, typed=True)
    engine._session_settings = scoped
    tools = await engine._setup_tools(scoped)
    assert {t["name"] for t in tools.all} == {"get_current_time", "get_date_info"}
    assert "Unknown tool" not in await engine._dispatch_tool_call("get_current_time", {})
    assert "Unknown tool" in await engine._dispatch_tool_call("send_message", {})
    engine._toolset = None
    assert "Unknown tool" in await engine._dispatch_tool_call("get_current_time", {})


async def test_delegation_rejects_a_project_kept_alive_by_another_agent():
    handler = _ProjectDelegation(SimpleNamespace(), "current", None, frozenset({"granted"}))
    result = await handler.handle("current", "ai", {"agent": "old", "task": "Read this"})
    assert "unavailable" in result["error"]


async def test_recall_only_lists_this_agents_conversations(qapp, monkeypatch):
    recall = AsyncMock(return_value="[]")
    monkeypatch.setattr(memory, "recall_conversations", recall)
    mine = Conversation(profile_id=AGENT.id)
    other = Conversation()
    monkeypatch.setattr(ConversationStore, "list", lambda self: [mine, other])
    engine = Engine()
    for key, thread in ((AGENT.id, mine), (CONVERSATION, other)):
        engine._session_settings = {SETTING: key}
        await engine._recall_conversations({})
        assert recall.await_args.kwargs["catalogue"] == [thread]


def test_read_before_write_preserves_old_threads_on_migration():
    store = ConversationStore()
    original = Conversation()
    original.update([{"kind": "message", "role": "user", "text": "Old chat"}])
    store.save(original)
    with sqlite3.connect(store.path) as db:
        db.execute("ALTER TABLE ui_conversations DROP COLUMN profile_id")
    assert store.list()[0].profile_id == CONVERSATION
    assert store.get(original.id).profile_id == CONVERSATION
    newer = Conversation(profile_id=AGENT.id)
    newer.update(original.entries)
    store.save(newer)
    assert {thread.profile_id for thread in store.list()} == {AGENT.id, CONVERSATION}
    assert store.get(original.id).entries == original.entries


def test_deleted_profile_keeps_draft_and_blocks_text_and_live(qtbot, monkeypatch):
    monkeypatch.setattr("roomkit_assistant.text_chat.is_available", lambda _: True)
    monkeypatch.setattr(
        "roomkit_assistant.widgets.main_window.load_settings", lambda: dict(SETTINGS)
    )
    window = MainWindow()
    qtbot.addWidget(window)
    start = AsyncMock()
    monkeypatch.setattr(window._engine, "start", start)
    window._history.current = Conversation(profile_id=AGENT.id)
    window._controls._input.setPlainText("Keep this private")
    window._on_send("Keep this private")
    window._on_start()
    start.assert_not_called()
    assert window._history.current.profile_id == AGENT.id
    assert window._controls._input.toPlainText() == "Keep this private"


def test_new_chat_override_is_pinned_across_live_and_restart(qtbot):
    save_settings({"agent_profiles": library()})
    window = MainWindow()
    qtbot.addWidget(window)
    history = window._history
    history.show()
    picker = history.drawer.agent
    assert picker.currentData() == CONVERSATION
    picker.setCurrentIndex(picker.findData(AGENT.id))
    history.drawer._new.click()
    first = load_settings()
    room, _ = history.prepare(first, typed=True)
    assert first[SETTING] == AGENT.id and load_settings()[SETTING] == CONVERSATION
    window._chat.add_transcription("Montreal", "user", True)
    history.save()
    reopened = MainWindow()
    qtbot.addWidget(reopened)
    active = reopened._history
    active.select(room)
    voice = load_settings()
    same, context = active.prepare(voice)
    assert same == room and "Montreal" in context and voice[SETTING] == AGENT.id
    with pytest.raises(ValueError, match="unavailable"):
        active.prepare({SETTING: CONVERSATION, "agent_profiles": ""}, typed=True)
    active.new()
    active.prepare(load_settings())
    assert active.current.profile_id == CONVERSATION


@pytest.mark.parametrize("first", ["conversation", "agent_profiles"])
def test_chat_and_call_defaults_are_independent_and_keep_drafts(qtbot, first):
    save_settings({"agent_profiles": library(), "disabled_tools": '["web_fetch"]'})
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel._navigate(first)
    if first == "conversation":
        panel.page(first).manage_agents.click()
    page = panel.page("agent_profiles")
    page.catalog.rows[1].manage.click()
    editor = page.editor
    editor.display_name.setText("Matcha")
    editor.prompt.setPlainText("Plan a trip.")
    editor.personality.setCurrentIndex(editor.personality.findData("Professional"))
    editor.tabs.bar.setCurrentIndex(1)
    editor.tools.search.setText("Web")
    assert not editor.tools.toggles["web_fetch"].isEnabled()
    editor.tools.toggles["web_search"].click()
    page.chat_default.click()
    page.back.click()
    page.conversations.click()
    choice = panel.page("conversation").agent
    assert choice.currentData() == AGENT.id
    choice.setCurrentIndex(0)
    assert page._chat == CONVERSATION
    choice.setCurrentIndex(1)
    assert load_settings()[SETTING] == CONVERSATION
    panel.reject()
    saved = load_settings()
    assert saved["phone_profile_id"] == CONVERSATION
    profile = desktop_profiles.selected(saved)
    assert profile.display_name == "Matcha" and profile.personality == "Professional"
    assert profile.instructions == "Plan a trip." and profile.tools == ("web_search",)
    assert profile.call_instructions == AGENT.call_instructions
