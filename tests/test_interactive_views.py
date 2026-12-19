"""Exercise the native service, the desktop thread and the Qt controls together."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import roomkit_tools
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFrame, QLabel, QLineEdit, QPushButton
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
    panel.submitted.connect(lambda message, summary: clicks.append(message))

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
async def test_text_outline_becomes_sections_without_interpreting_markup(qtbot):
    service = InteractiveViews.create()
    panel = InteractiveView()
    qtbot.addWidget(panel)
    lines = ["# Rome", "## Winter", "Visit **the Forum**", "### Summer", "<b>Walk</b>"]
    nodes = [{"kind": "text", "id": f"t{i}", "text": line} for i, line in enumerate(lines)]
    await service.call("show_ui", {"components": nodes}, lambda: True, panel.present)
    cards = panel.findChildren(QFrame, "viewCard")
    assert len(cards) == 2
    assert [w.text() for w in cards[0].findChildren(QLabel)] == ["Winter", "Visit the Forum"]
    last = cards[1].findChildren(QLabel)[-1]
    assert last.text() == "<b>Walk</b>" and last.textFormat() == Qt.PlainText


@NATIVE
async def test_tabs_and_multiple_choices(qtbot):
    service = InteractiveViews.create()
    panel = InteractiveView()
    qtbot.addWidget(panel)
    panel.set_session(EngineState.READY, typed=True)
    clicks = []
    panel.submitted.connect(lambda message, summary: clicks.append((message, summary)))
    screen = {
        "components": [
            {
                "kind": "tabs",
                "id": "days",
                "tabs": [{"title": "One", "child": "one"}, {"title": "Two", "child": "two"}],
            },
            {"kind": "text", "id": "one", "text": "Rome"},
            {"kind": "text", "id": "two", "text": "Naples"},
            {"kind": "text_field", "id": "other", "label": "Other"},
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
    panel.findChild(QLineEdit).setText("Not part of this action")
    tabs = panel.findChildren(QPushButton, "viewTab")
    assert [button.accessibleName() for button in tabs] == ["One", "Two"]
    tabs[1].click()
    assert tabs[1].isChecked() and not tabs[0].isChecked()
    assert any(w.text() == "Naples" and w.isVisibleTo(panel) for w in panel.findChildren(QLabel))
    for button in panel.findChildren(QPushButton, "viewChoice"):
        button.click()
    assert not clicks
    assert panel.immersive
    panel.back_to_chat()
    assert not panel.immersive and panel._body.isHidden()
    panel._toggle.click()
    assert panel.immersive and tabs[1].isChecked()
    assert not clicks
    panel.findChild(QPushButton, "viewSubmit").click()
    message, summary = clicks[0]
    assert message["action"]["context"]["options"] == ["Train", "Bus"]
    assert summary == "Select\nOptions · Train, Bus"
    panel.set_session(EngineState.STOPPING, typed=True)
    assert panel.isHidden() and not panel._values


@NATIVE
async def test_close_discards_inputs_and_rejects_late_updates(qtbot):
    service = InteractiveViews.create()
    panel = InteractiveView()
    qtbot.addWidget(panel)
    panel.set_session(EngineState.READY, typed=True)
    submitted = []
    panel.submitted.connect(lambda message, summary: submitted.append(message))
    await service.call("show_ui", FORM, lambda: True, panel.present)
    field = panel.findChild(QLineEdit)
    field.setText("Unsent")
    toggle = panel.findChild(QPushButton, "viewToggle")
    toggle.click()
    assert panel._body.isHidden() and not panel.isHidden()
    toggle.click()
    assert field.text() == "Unsent" and not panel._body.isHidden()
    toggle.click()
    close = panel.findChild(QPushButton, "viewClose")
    assert close.isVisibleTo(panel)
    with qtbot.waitSignal(panel.dismissed, timeout=1000):
        close.click()
    assert panel.isHidden() and panel._body.widget() is None
    assert not panel._values and not panel._nodes and not submitted
    # A replacement already being rendered must not undo the local dismissal.
    patch = {"revision": 1, "replace": True, **FORM}
    await service.call("update_ui", patch, lambda: True, panel.present)
    assert panel.isHidden() and not panel._values
    await service.dismiss()
    with pytest.raises(ToolRefusedError, match="closed"):
        await service.call("update_ui", patch, lambda: True, panel.present)
    await service.call("show_ui", FORM, lambda: True, panel.present)
    assert not panel.isHidden() and panel.findChild(QLineEdit).text() == ""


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
        transcript = []
        engine.transcription.connect(lambda text, *_: transcript.append(text))
        await engine.answer_view(event, "Plan\nCity · Rome")
        await engine.answer_view(event, "Plan\nCity · Rome")
        assert transcript == ["Plan\nCity · Rome"]
        kit.process_inbound.assert_awaited_once()
        message = kit.process_inbound.await_args.args[0]
        assert message.channel_id == "voice" and message.sender_id == "local-user"
        assert '"city":"Rome"' in message.content.body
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
        if len(self.calls) in (1, 5):
            return AIResponse(
                content="",
                tool_calls=[
                    AIToolCall(id=f"show{len(self.calls)}", name="show_ui", arguments=FORM)
                ],
            )
        if len(self.calls) == 3:
            details = {
                "kind": "metrics",
                "id": "itinerary",
                "items": [{"label": "Length", "value": "3 days", "icon": "calendar"}],
            }
            update = {"revision": 1, "replace": True, "components": [details]}
            return AIResponse(
                content="", tool_calls=[AIToolCall(id="next", name="update_ui", arguments=update)]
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
        panel = window._interactive
        assert panel.immersive and window._conversation_stack.isHidden()
        assert not window._controls.isHidden()
        panel._back.click()
        assert not window._conversation_stack.isHidden() and panel._body.isHidden()
        assert window._controls.has_draft() and len(provider.calls) == 2
        panel._toggle.click()
        assert window._conversation_stack.isHidden() and panel.immersive
        assert panel.findChild(QLineEdit).text() == "Rome"
        qtbot.keyClick(window, Qt.Key_Escape)
        assert not window._conversation_stack.isHidden()
        panel._toggle.click()
        assert panel.immersive and window._controls.has_draft()
        window._start_pending = True
        window._interactive.findChild(QPushButton, "viewSubmit").click()
        assert not window._interactive._body.isHidden()
        assert window._interactive.findChild(QLineEdit).isEnabled()
        window._start_pending = False
        window._interactive.findChild(QPushButton, "viewSubmit").click()
        async with asyncio.timeout(5):
            for _ in range(400):
                if (
                    len(provider.calls) == 4
                    and window._engine.state == EngineState.READY
                    and not window._start_pending
                ):
                    break
                await asyncio.sleep(0.01)
        assert len(provider.calls) == 4
        assert window._engine._room_id == room and window._controls.has_draft()
        turn = str(next(m for m in reversed(provider.calls[2].messages) if m.role == "user"))
        assert "Rome" in turn and "revision" in turn and "unsent draft" not in turn
        replies = [e["text"] for e in window._chat.snapshot() if e.get("role") == "user"]
        assert replies[-1] == "Plan\nCity · Rome\nGuided tour · ✗"
        assert window._interactive.findChild(QLineEdit) is None
        assert any(w.text() == "3 days" for w in window._interactive.findChildren(QLabel))
        assert not panel.immersive and not window._conversation_stack.isHidden()
        # Closing the result ends only this surface. The room and draft stay live.
        window._interactive.findChild(QPushButton, "viewClose").click()
        assert window._interactive.isHidden()
        assert len(provider.calls) == 4
        assert window._engine._room_id == room and window._controls.has_draft()
        window._on_send("Another form")
        await asyncio.wait_for(window._request_task, 5)
        assert len(provider.calls) == 6 and window._engine._room_id == room
        assert not window._interactive.isHidden()
        assert window._interactive.findChild(QLineEdit).text() == ""
        assert window._conversation_stack.isHidden()
        panel._close.click()
        assert not window._conversation_stack.isHidden()
    finally:
        await window._engine.shutdown()
