"""Exercise model routing with isolated settings and synthetic desktop / WhatsApp turns."""

import json
from unittest.mock import AsyncMock, Mock

import pytest
import test_whatsapp_groups
import test_whatsapp_memory
from roomkit.models import ProviderResult
from roomkit.providers.ai.mock import MockAIProvider
from roomkit.sources import SourceStatus
from test_engine_text import SETTINGS, TestProvider
from test_engine_text import setup_text as setup_text
from test_whatsapp_access import message
from test_whatsapp_agents import MATCHA, SECONDARY, library
from test_whatsapp_chat import until
from test_whatsapp_groups import FAMILY, grants
from test_whatsapp_groups import message as group_message
from test_whatsapp_guests import FIRST, SECOND, A, B, text

from roomkit_assistant import (
    agent_permissions,
    desktop_profiles,
    providers,
    whatsapp_agents,
    whatsapp_chat,
    whatsapp_groups,
    whatsapp_guests,
    whatsapp_media,
    whatsapp_replies,
    whatsapp_welcome,
)
from roomkit_assistant.agent_profiles import CONVERSATION, AgentLibrary, AgentProfile
from roomkit_assistant.providers import llamacpp
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.text_chat import text_chat_unavailable
from roomkit_assistant.widgets.main_window import MainWindow
from roomkit_assistant.widgets.settings.llm_roles import assignments
from roomkit_assistant.widgets.settings.panel import SettingsPanel

setup = test_whatsapp_memory.setup
family_device = test_whatsapp_groups.linked
CUSTOM = MATCHA.model_copy(update={"text_provider": "gemini", "text_model": "agent-chat"})
LOCAL = SECONDARY.model_copy(update={"text_provider": "local", "text_model": "local-chat"})


def test_old_library_follows_changes_and_invalid_overrides_are_rejected():
    data = json.loads(library(MATCHA))
    for entry in data["profiles"]:
        del entry["text_provider"], entry["text_model"]
    old = AgentLibrary.read(json.dumps(data))
    assert old.profiles[1] == MATCHA
    for model in ("old", "new"):
        settings = {"text_llm_provider": "openai", "text_openai_model": model}
        assert old.profiles[1].text_settings(settings) == settings
    for provider, model in (
        ("", "pinned"),
        ("missing", "model"),
        ("local", ""),
        ("openai", "  "),
        ("gemini", "line\nbreak"),
        ("local", "https://user:secret@example.test"),
    ):
        with pytest.raises(ValueError):
            AgentProfile(id=MATCHA.id, name="Bad", text_provider=provider, text_model=model)
    with pytest.raises(ValueError):
        AgentProfile(id=CONVERSATION, name="Conversation", text_provider="local", text_model="bot")


async def test_engine_reopens_pinned_thread_on_model_change(setup_text, monkeypatch):
    first, second = TestProvider(), TestProvider()
    engine = setup_text(first)
    create = Mock(side_effect=[first, second])
    monkeypatch.setattr("roomkit_assistant.engine_text.create_ai_provider", create)
    settings = {
        **SETTINGS,
        desktop_profiles.SETTING: CUSTOM.id,
        "api_key": "test",
        "text_llm_provider": "openai",
        "text_gemini_thinking": "low",
        "agent_profiles": library(CUSTOM),
    }
    assert text_chat_unavailable(settings)
    await engine.start(settings, text="Hello", conversation_id="thread")
    assert first.contexts
    name, scoped = create.call_args.args
    assert name == "gemini" and scoped["vc_gemini_model"] == "agent-chat"
    assert scoped["vc_gemini_thinking"] == "low" and create.call_args.kwargs["role"] == "text"
    updated = CUSTOM.model_copy(update={"text_model": "other-model"})
    await engine.start(
        {**settings, "agent_profiles": library(updated)}, text="Again", conversation_id="thread"
    )
    assert first.closed and second.contexts
    assert create.call_args.args[1]["vc_gemini_model"] == "other-model"
    assert "text_gemini_model" not in settings and settings["text_llm_provider"] == "openai"
    assert (
        desktop_profiles.session_settings(settings, CUSTOM, typed=False)["text_llm_provider"]
        == "openai"
    )


def test_composer_and_titles_follow_new_and_restored_threads(qtbot, monkeypatch):
    monkeypatch.setattr("roomkit_assistant.text_chat.is_available", lambda _: True)
    settings = {**SETTINGS, "agent_profiles": library(CUSTOM, LOCAL)}
    monkeypatch.setattr("roomkit_assistant.widgets.main_window.load_settings", settings.copy)
    window = MainWindow()
    qtbot.addWidget(window)
    history = window._history
    history.new(CUSTOM.id)
    assert "Gemini" in window._controls._unavailable
    assert "Agent profiles" in window._controls._input.toolTip()
    window._controls._input.setPlainText("Draft")
    window._on_send("Draft")
    assert history.current is None and window._controls._input.toPlainText() == "Draft"
    settings["api_key"] = "test"
    window._refresh_text_availability()
    assert not window._controls._unavailable
    history.prepare(settings.copy(), typed=True)
    assert whatsapp_media.photo_target(history._title_settings) == ("gemini", "agent-chat", "")
    pinned = history.current
    history.new(LOCAL.id)
    assert whatsapp_media.photo_target(history.text_settings(settings))[:2] == (
        "local",
        "local-chat",
    )
    history.open_for_event(pinned)
    assert history.text_settings(settings)["text_gemini_model"] == "agent-chat"
    history.prepare(settings.copy())
    assert "text_gemini_model" not in history._title_settings


def test_profile_draft_preserves_external_models_and_can_restore_defaults(qtbot, monkeypatch):
    monkeypatch.setattr("roomkit_assistant.text_chat.is_available", lambda _: True)
    save_settings(
        {
            "agent_profiles": library(CUSTOM),
            "text_llm_provider": "openai",
            "text_openai_model": "shared-model",
            "openai_api_key": "test",
        }
    )
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel._navigate("agent_profiles")
    page = panel.page("agent_profiles")
    page._edit(0)
    fields = page.editor.text
    assert not fields.provider.isEnabled() and "shared-model" in fields.model.currentText()
    page._edit(1)
    assert fields.model.currentText() == CUSTOM.text_model
    assert "Gemini" in fields.warning.text()
    fields.provider.setCurrentIndex(fields.provider.findData("local"))
    assert fields.warning.text() and page.profiles[CUSTOM.id] == CUSTOM
    fields.model.setEditText("qwen:latest")
    assert not fields.warning.text()
    panel._navigate("conversation")
    panel._sidebar.select_page("agent_profiles")
    assert page._active == CUSTOM.id
    assert fields.model.currentText() == "qwen:latest"
    assert page.profiles[CUSTOM.id].revision == CUSTOM.revision + 1
    fields.provider.setCurrentIndex(0)
    assert not fields.model.isEnabled() and "shared-model" in fields.model.currentText()
    fields.provider.setCurrentIndex(fields.provider.findData("gemini"))
    assert fields.model.currentText() == CUSTOM.text_model
    assert page.profiles[CUSTOM.id] == CUSTOM
    fields.provider.setCurrentIndex(fields.provider.findData("openai"))
    fields.model.setEditText("per-agent")
    panel.accept()
    saved = load_settings()
    agent = AgentLibrary.read(saved["agent_profiles"]).by_id()[CUSTOM.id]
    assert agent.text_provider == "openai" and agent.text_model == "per-agent"
    assert saved["text_openai_model"] == "shared-model" and agent.model == CUSTOM.model


def test_permissions_read_scoped_vision_and_tool_switches(monkeypatch):
    monkeypatch.setattr("roomkit_assistant.text_chat.is_available", lambda _: True)

    def photo(settings):
        return "No vision" if whatsapp_media.photo_target(settings)[1] == "local-chat" else ""

    monkeypatch.setattr(agent_permissions, "image_chat_unavailable", photo)
    agent = LOCAL.model_copy(update={"tools": ("get_current_time",)})
    settings = {**SETTINGS, "text_local_tools": False}
    cells = agent_permissions.desktop(settings, agent, ["get_current_time"], live=False)
    assert cells["messages"].state == "Allowed"
    assert cells["photos"].reason == "No vision" and cells["photos"].target == "profile:text"
    assert cells["get_current_time"].state == "Off"


def test_local_assignments_and_independent_server_lifetimes(monkeypatch):
    gguf = CUSTOM.model_copy(update={"text_provider": "llamacpp", "text_model": "demo:Q4"})
    mirai = LOCAL.model_copy(update={"text_provider": "uzu", "text_model": "demo-mirai"})
    settings = {"agent_profiles": library(gguf, mirai)}
    monkeypatch.setattr("roomkit_assistant.gguf_models.cached", lambda model: None)
    used = assignments(settings)
    assert used["uzu", "demo-mirai"] == [f"Agent · {mirai.name}"]
    assert used["llamacpp", "demo:Q4"] == [f"Agent · {gguf.name}"]
    monkeypatch.setattr(providers, "require", lambda _: None)
    monkeypatch.setattr(llamacpp, "create", lambda settings, role: role)
    role = providers.create_ai_provider("llamacpp", gguf.text_settings(settings), role="text")
    assert role != "text"
    server = Mock()
    monkeypatch.setattr(llamacpp, "_servers", {role: (("demo:Q4", None), server)})
    llamacpp.release_unused(settings)
    server.shutdown.assert_not_called()
    llamacpp.release_unused({})
    server.shutdown.assert_called_once()


async def test_owner_inherited_and_overridden_guest_routes_without_a_global_model(
    setup, monkeypatch
):
    setup.configure(agent_id=CUSTOM.id)
    policy = whatsapp_guests.Guests(
        grant=setup.role.guest_grant,
        approved=(FIRST, SECOND),
        agent_id=CUSTOM.id,
        permissions=(whatsapp_guests.GuestPermissions(guest=SECOND, agent_id=LOCAL.id),),
    )
    save_settings(
        {
            "agent_profiles": library(CUSTOM, LOCAL),
            "api_key": "test",
            whatsapp_guests.SETTING: policy.model_dump_json(),
        }
    )
    monkeypatch.setattr("roomkit_assistant.text_chat.is_available", lambda _: True)
    monkeypatch.setattr(whatsapp_chat, "text_chat_unavailable", text_chat_unavailable)
    monkeypatch.setattr(whatsapp_guests, "text_chat_unavailable", text_chat_unavailable)
    assert text_chat_unavailable(load_settings())
    setup.service.start()
    try:
        await until(lambda: setup.service.connected)
        source = setup.bot.source
        await source.receive(message("Hello"))
        for sender, key in ((A, FIRST), (B, SECOND)):
            await source.receive(text(sender, "Hello"))
            await setup.service._session.guests.inboxes[key].task
        calls = whatsapp_replies.create_ai_provider.call_args_list
        assert [call.args[0] for call in calls] == ["gemini", "gemini", "local"]
        assert calls[-1].args[1]["vc_local_model"] == "local-chat"
        owner = setup.service._session.permissions.owner_chat
        call, _ = whatsapp_agents.private(load_settings(), owner, call=True)
        assert call["model"] == CUSTOM.model and call["text_llm_provider"] == "openai"
    finally:
        await setup.service.stop()


async def test_group_uses_profile_model_with_no_global_model(family_device, monkeypatch):
    profile = whatsapp_groups.Profile(agent_id=CUSTOM.id, name="Chai", by_name=True)
    save_settings(
        {
            "whatsapp_enabled": True,
            "agent_profiles": library(CUSTOM),
            "api_key": "test",
            "text_llm_provider": "openai",
            whatsapp_groups.SETTING: grants(family_device, {FAMILY: profile}),
        }
    )
    monkeypatch.setattr("roomkit_assistant.text_chat.is_available", lambda _: True)
    monkeypatch.setattr(whatsapp_chat, "text_chat_unavailable", text_chat_unavailable)
    monkeypatch.setattr(whatsapp_groups, "text_chat_unavailable", text_chat_unavailable)
    create = Mock(return_value=MockAIProvider(responses=["Yes"]))
    monkeypatch.setattr(whatsapp_groups, "create_ai_provider", create)
    service = whatsapp_chat.WhatsAppChat()
    service.start()
    try:
        await until(lambda: service.connected)
        await service._session.source.receive(group_message("1", "Chai hello"))
        await service._session.groups[whatsapp_groups.group_key(FAMILY)].inbox.task
        assert create.call_args.args[0] == "gemini"
        assert create.call_args.args[1]["vc_gemini_model"] == "agent-chat"
    finally:
        await service.stop()


async def test_welcome_checks_each_guest_and_never_substitutes_the_global_model(
    setup, monkeypatch
):
    policy = whatsapp_guests.Guests(
        grant=setup.role.guest_grant,
        approved=(FIRST, SECOND),
        agent_id=CUSTOM.id,
        permissions=(whatsapp_guests.GuestPermissions(guest=SECOND, agent_id=LOCAL.id),),
    )
    monkeypatch.setattr("roomkit_assistant.text_chat.is_available", lambda _: True)
    settings = {**SETTINGS, "agent_profiles": library(CUSTOM, LOCAL)}
    assert not text_chat_unavailable(settings)
    assert text_chat_unavailable(CUSTOM.text_settings(settings))
    queue = whatsapp_welcome.Welcomes()
    queue.sync(setup.role, None, None)
    queue.stage(policy.grant, FIRST, A)
    queue.stage(policy.grant, SECOND, B)
    queue.sync(setup.role, None, policy)
    source = Mock(status=SourceStatus.CONNECTED)
    source.send_text = AsyncMock(
        return_value=ProviderResult(success=True, provider_message_id="id")
    )
    await queue.deliver(
        source,
        lambda: True,
        None,
        policy,
        "",
        settings,
        media=False,
        text_unavailable=text_chat_unavailable,
    )
    source.send_text.assert_awaited_once()
    recipient, body = source.send_text.await_args.args
    assert recipient == SECOND.recipient(B) and LOCAL.name in body
    assert "Welcome not sent" in queue.guest_problem and not queue.pending


def test_picker_keeps_pinned_ids_for_all_providers_without_fetching_models(qtbot, monkeypatch):
    from roomkit_assistant.widgets.settings import llm_fields
    from roomkit_assistant.widgets.settings.agent_text_model import AgentTextModel
    from roomkit_assistant.widgets.settings.whatsapp_agent import WhatsAppAgentPicker

    monkeypatch.setattr(llm_fields, "list_chatgpt_models", Mock(side_effect=AssertionError))
    monkeypatch.setattr(llm_fields.hub, "cached_models", list)
    monkeypatch.setattr("roomkit_assistant.text_chat.is_available", lambda _: False)
    editor = AgentTextModel(SETTINGS)
    picker = WhatsAppAgentPicker("guest", None)
    qtbot.addWidget(editor)
    qtbot.addWidget(picker)
    picker.set_default(CUSTOM.id)
    for _, key in providers.LLM_PROVIDERS:
        model = "/private/models/example.gguf" if key == "llamacpp" else "saved-id"
        values = {"text_provider": key, "text_model": model}
        profile = CUSTOM.model_copy(update=values)
        editor.show_profile(profile)
        assert editor.values() == values
        picker.set_profiles({profile.id: profile})
        assert "Text replies" in picker.summary.text()
        assert "/private/" not in picker.summary.text()
    editor.show_profile(SECONDARY)
    assert editor.values() == {"text_provider": "", "text_model": ""}
