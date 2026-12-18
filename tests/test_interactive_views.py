"""Exercise the native service, the desktop thread and the Qt controls together."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import roomkit_tools
from PySide6.QtWidgets import QCheckBox, QLabel, QLineEdit, QPushButton, QTabWidget
from roomkit.core.exceptions import ToolRefusedError
from roomkit.providers.ai import AIProvider, AIResponse, AIToolCall

from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.interactive_views import InteractiveViews
from roomkit_assistant.tool_catalog import VIEW_TOOLS
from roomkit_assistant.tool_history import start_row
from roomkit_assistant.toolset import SESSION_TOOLS
from roomkit_assistant.widgets.interactive_view import InteractiveView

NATIVE = pytest.mark.skipif(not hasattr(roomkit_tools, "UiSession"), reason="pre-A2UI wheel")
FORM = {
    "components": [
        {"kind": "text", "id": "title", "text": "# Where would you like to go?"},
        {"kind": "text_field", "id": "city", "label": "City"},
        {"kind": "check_box", "id": "tour", "label": "Guided tour"},
        {"kind": "button", "id": "plan", "label": "Plan", "fields": ["city", "tour"]},
    ]
}


def test_private_tools_and_older_installations(monkeypatch):
    monkeypatch.delattr(roomkit_tools, "UiSession", raising=False)
    assert InteractiveViews.create() is None
    for name in VIEW_TOOLS:
        assert name in SESSION_TOOLS
        row = start_row(name, FORM, "private", None)
        assert not row.intent and row.arguments_json == "{}"


@NATIVE
async def test_revision_binding_and_lifecycle(qtbot):
    service = InteractiveViews.create()
    panel = InteractiveView()
    qtbot.addWidget(panel)
    panel.set_session(EngineState.ACTIVE, typed=False)
    clicks = []
    panel.submitted.connect(clicks.append)

    async def call(name, args):
        return await asyncio.wait_for(service.call(name, args, lambda: True, panel.present), 2)

    assert await call("show_ui", FORM) == "UI open (revision 1)."
    panel.findChild(QLineEdit).setText("é" * 1025)
    panel.findChild(QPushButton, "viewSubmit").click()
    assert not clicks
    panel.findChild(QLineEdit).setText("Roma")
    panel.findChild(QCheckBox).click()
    panel.findChild(QPushButton, "viewSubmit").click()
    assert len(clicks) == 1 and panel._body.isHidden()
    patch = {"revision": 1, "components": [{"kind": "text", "id": "title", "text": "<b>Trip</b>"}]}
    await call("update_ui", patch)
    assert panel.findChild(QLineEdit).text() == "Roma"
    assert any(label.text() == "<b>Trip</b>" for label in panel.findChildren(QLabel))
    with pytest.raises(roomkit_tools.InvalidInputError):
        await service.reply(clicks[0])
    with pytest.raises(ToolRefusedError):
        await call("update_ui", patch)
    button = panel.findChild(QPushButton, "viewSubmit")
    button.click()
    button.click()
    assert len(clicks) == 2
    assert json.loads((await service.reply(clicks[1])).removeprefix("Form reply ")) == {
        "button": "plan",
        "fields": {"city": "Roma", "tour": True},
        "revision": 2,
    }
    with pytest.raises(roomkit_tools.InvalidInputError):
        await service.reply(clicks[1])
    await call("dismiss_ui", {"revision": 2})
    assert panel.isHidden() and not panel._values


@NATIVE
async def test_tabs_and_multiple_choices(qtbot):
    service = InteractiveViews.create()
    panel = InteractiveView()
    qtbot.addWidget(panel)
    panel.set_session(EngineState.READY, typed=True)
    clicks = []
    panel.submitted.connect(clicks.append)
    screen = {
        "components": [
            {
                "kind": "tabs",
                "id": "days",
                "tabs": [{"title": "One", "child": "one"}, {"title": "Two", "child": "two"}],
            },
            {"kind": "text", "id": "one", "text": "Rome"},
            {"kind": "text", "id": "two", "text": "Naples"},
            {
                "kind": "choice_picker",
                "id": "options",
                "label": "Options",
                "options": ["Train", "Bus"],
                "multiple": True,
            },
            {"kind": "button", "id": "book", "label": "Select", "fields": ["options"]},
        ]
    }
    await service.call("show_ui", screen, lambda: True, panel.present)
    panel.findChild(QTabWidget).setCurrentIndex(1)
    for button in panel.findChildren(QPushButton, "viewChoice"):
        button.click()
    assert not clicks
    panel.findChild(QPushButton, "viewSubmit").click()
    assert clicks[0]["action"]["context"]["options"] == ["Train", "Bus"]
    panel.set_session(EngineState.STOPPING, typed=True)
    assert panel.isHidden() and not panel._values


@NATIVE
async def test_voice_reply_is_a_new_user_turn_and_is_scoped(qapp, monkeypatch):
    engine = Engine()
    messages = []
    engine.present_view = messages.append
    monkeypatch.setattr(engine, "_finalize_event_loop", AsyncMock())
    settings = {"conversation_mode": "voice_channel", "conversation_memory": False}
    try:
        tools = await engine._setup_tools(settings)
        assert set(VIEW_TOOLS) <= {tool["name"] for tool in tools.builtin}
        engine._state = EngineState.ACTIVE
        kit = SimpleNamespace(
            process_inbound=AsyncMock(return_value=SimpleNamespace(blocked=False, error=None))
        )
        monkeypatch.setattr(engine, "_kit", kit)
        result = await engine._handle_tool_call("show_ui", FORM)
        assert result == "UI open (revision 1)." and len(messages) == 1
        surface = messages[0]["messages"][0]["createSurface"]
        event = {
            "version": "1.0",
            "action": {
                "surfaceId": surface["surfaceId"],
                "sourceComponentId": "plan",
                "name": "plan",
                "timestamp": "2026-12-18T00:00:00Z",
                "context": {"revision": 1, "city": "Rome", "tour": True},
            },
        }
        await engine.answer_view(event)
        await engine.answer_view(event)
        kit.process_inbound.assert_awaited_once()
        message = kit.process_inbound.await_args.args[0]
        assert message.channel_id == "voice" and message.sender_id == "local-user"
        assert "Rome" in message.content.body
        engine._state = EngineState.IDLE
        for restricted in (
            settings | {"disabled_tools": '["show_ui"]'},
            {"conversation_mode": "realtime"},
        ):
            tools = await engine._setup_tools(restricted)
            assert not set(VIEW_TOOLS).intersection(t["name"] for t in tools.builtin)
            assert "Unknown tool" in await engine._handle_tool_call("show_ui", FORM)
    finally:
        engine._kit = None
        await engine.shutdown()


class TripProvider(AIProvider):
    model_name = "test-trip"

    def __init__(self):
        self.calls = []

    async def generate(self, context):
        self.calls.append(context)
        if len(self.calls) == 1:
            return AIResponse(
                content="", tool_calls=[AIToolCall(id="show", name="show_ui", arguments=FORM)]
            )
        return AIResponse(content="Choose a city." if len(self.calls) == 2 else "Ready.")


@NATIVE
async def test_chat_click_returns_to_the_same_thread_with_draft_intact(qtbot, monkeypatch):
    from roomkit_assistant.widgets.main_window import MainWindow

    provider = TripProvider()
    settings = {
        "vc_llm_provider": "anthropic",
        "anthropic_api_key": "test-only",
        "conversation_memory": False,
        "tool_search": "off",
    }
    monkeypatch.setattr("roomkit_assistant.text_chat.is_available", lambda _: True)
    monkeypatch.setattr(
        "roomkit_assistant.engine_text.create_ai_provider", lambda *a, **k: provider
    )
    monkeypatch.setattr(Engine, "_finalize_event_loop", AsyncMock())
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(
        "roomkit_assistant.widgets.main_window.load_settings", lambda: dict(settings)
    )
    monkeypatch.setattr(window._engine, "_load_all_skills", AsyncMock(return_value=None))
    try:
        window._on_send("Build me a form")
        await asyncio.wait_for(window._request_task, 5)
        assert window._engine.state == EngineState.READY
        assert len(provider.calls) == 2
        assert not window._interactive.isHidden()
        room = window._engine._room_id
        window._controls.draft_question("unsent draft")
        window._interactive.findChild(QLineEdit).setText("Rome")
        window._interactive.findChild(QPushButton, "viewSubmit").click()
        async with asyncio.timeout(5):
            for _ in range(400):
                if len(provider.calls) == 3 and window._engine.state == EngineState.READY:
                    break
                await asyncio.sleep(0.01)
        assert len(provider.calls) == 3
        assert window._engine._room_id == room and window._controls.has_draft()
        assert "Rome" in str(provider.calls[-1].messages[-1])
        assert "unsent draft" not in str(provider.calls[-1].messages[-1])
    finally:
        await window._engine.shutdown()
