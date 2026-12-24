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
    assert panel._progress.isHidden()
    panel.findChild(QLineEdit).setText("Roma")
    panel.findChild(QCheckBox).click()
    panel.findChild(QPushButton, "viewSubmit").click()
    assert len(clicks) == 1 and panel.immersive
    assert panel._progress.isVisibleTo(panel) and panel._hint.isHidden()
    patch = {"revision": 1, "components": [{"kind": "text", "id": "title", "text": "<b>Trip</b>"}]}
    await call("update_ui", patch)
    assert panel._progress.isHidden()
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
    # Late completion of the voice turn cannot clear a new submission.
    panel.finish_action(clicks[0])
    assert panel._progress.isVisibleTo(panel)
    panel.finish_action(clicks[1])
    assert panel._progress.isHidden() and panel._body.isHidden()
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
            {"conversation_mode": "realtime", "model": "gemini-live-duplex-1"},
            {"conversation_mode": "realtime", "provider": "openai_live"},
            {"conversation_mode": "realtime", "disabled_tools": '["show_ui"]'},
        ):
            tools = await engine._setup_tools(restricted)
            assert not set(VIEW_TOOLS).intersection(t["name"] for t in tools.builtin)
            assert "Unknown tool" in await engine._handle_tool_call("show_ui", FORM)
        waiting = {"conversation_mode": "realtime", "join_call": True}
        for joined in (False, True):
            engine._call_apps = [("com.example.meet", "Meet")] if joined else []
            tools = await engine._setup_tools(waiting)
            offered = set(VIEW_TOOLS) & {t["name"] for t in tools.builtin}
            assert bool(offered) is not joined
        engine._call_apps = []
    finally:
        engine._kit = None
        await engine.shutdown()


@NATIVE
async def test_live_choice_page_uses_local_photo_and_fresh_fields(qtbot, tmp_path, monkeypatch):
    from pathlib import Path
    from shutil import copyfile

    from roomkit_assistant import view_assets
    from roomkit_assistant.widgets.interactive_photo import ViewPhoto

    photo = Path(view_assets.__file__).parent / "assets/lake-day.jpg"
    copyfile(photo, tmp_path / "lake.jpg")
    (tmp_path / "catalog.json").write_text('{"lake":"Lac en été"}')
    monkeypatch.setenv("ROOMKIT_ASSISTANT_UI_CATALOG", str(tmp_path))
    views = InteractiveViews.create(gemini_live=True)
    specs = {tool["name"]: tool["parameters"] for tool in views.definitions()}
    assert specs["show_ui"]["properties"]["asset"]["enum"] == ["lake"]
    assert specs["update_ui"]["required"] == ["revision"]
    assert "question" not in specs["dismiss_ui"]["properties"]
    assert "question" not in InteractiveViews.create().definitions()[0]["parameters"]["properties"]
    panel = InteractiveView()
    qtbot.addWidget(panel)
    panel.set_session(EngineState.ACTIVE, typed=False)
    clicks = []
    panel.submitted.connect(lambda message, _: clicks.append(message))
    page = {
        "question": "Quelle durée pour votre séjour au Japon ?",
        "options": ["1 à 2 semaines", "2 à 3 semaines", "Un mois ou plus"],
        "submit_label": "Suivant",
        "asset": "lake",
    }
    await views.call("show_ui", page, lambda: True, panel.present)
    assert panel.findChild(ViewPhoto).accessibleName() == "Lac en été"
    buttons = panel.findChildren(QPushButton, "viewChoice")
    assert [button.accessibleName() for button in buttons] == page["options"]
    buttons[1].click()
    submit = panel.findChild(QPushButton, "viewSubmit")
    assert submit.accessibleName() == "Suivant"
    submit.click()
    form = json.loads((await views.reply(clicks[0])).removeprefix("Form reply "))
    assert form["revision"] == 1 and form["fields"] == {"answer_0": ["2 à 3 semaines"]}

    update = page | {"revision": 1, "asset": "https://example.org/x", "question": "Et en Corée ?"}
    await views.call("update_ui", update, lambda: True, panel.present)
    assert not panel.findChild(ViewPhoto)
    assert panel._values == {"answer_1": []}
    with pytest.raises(ToolRefusedError, match="Stale"):
        await views.call("update_ui", update, lambda: True, panel.present)


@NATIVE
async def test_live_choice_rejection_does_not_log_form_contents(caplog):
    views = InteractiveViews.create(gemini_live=True)
    messages = []
    bad = {"question": "Private question", "options": ["One", "One"]}
    with pytest.raises(ToolRefusedError, match="distinct choices"):
        await views.call("show_ui", bad, lambda: True, messages.append)
    with pytest.raises(ToolRefusedError, match="alone"):
        await views.call("show_ui", bad | FORM, lambda: True, messages.append)
    nested = {"components": [{"kind": "card", "id": "box", "child": "secret_id"}]}
    with pytest.raises(ToolRefusedError, match="Missing component"):
        await views.call("show_ui", nested, lambda: True, messages.append)
    assert not messages
    assert "choices" in caplog.text and "missing-node" in caplog.text
    assert "Private question" not in caplog.text and "secret_id" not in caplog.text
    assert "revision 1" in await views.call("show_ui", FORM, lambda: True, messages.append)


async def test_live_submission_during_an_earlier_spoken_answer():
    views = InteractiveViews(None, gemini_live=True)
    inject = AsyncMock(return_value=SimpleNamespace(status="sent"))
    channel = SimpleNamespace(inject_text=inject)
    sent = asyncio.Event()
    views.live_speech(True)
    async with asyncio.timeout(2):
        reply = asyncio.create_task(views.send_live_reply(channel, "live", "data", sent.set))
        await sent.wait()
        views.live_speech(False)
        await asyncio.sleep(0)
        assert not reply.done()
        views.live_speech(True)
        views.live_speech(False)
        assert await reply
        sent.clear()
        inject.return_value = SimpleNamespace(status="not_sent")
        assert not await views.send_live_reply(channel, "live", "data", sent.set)
        assert not sent.is_set()


@NATIVE
async def test_gemini_live_view_round_trip(qtbot, monkeypatch):
    """Exercise the real provider's schema conversion and session with a local peer."""
    gemini = pytest.importorskip("roomkit_providers.realtime.gemini")
    server = pytest.importorskip("websockets.asyncio.server")
    from roomkit.voice.realtime import MockRealtimeTransport

    from roomkit_assistant.engine_realtime import _RealtimeMedia

    connected = asyncio.get_running_loop().create_future()

    async def accept(socket):
        setup = json.loads(await socket.recv())["setup"]
        connected.set_result((socket, setup))
        await socket.send('{"setupComplete":{}}')
        await socket.wait_closed()

    async with asyncio.timeout(10), server.serve(accept, "127.0.0.1", 0) as peer:
        port = peer.sockets[0].getsockname()[1]
        settings = {
            "provider": "gemini",
            "model": "gemini-live-1",
            "conversation_mode": "realtime",
            "tool_search_mode": "on",
            "conversation_memory": False,
        }
        provider = gemini.GeminiLiveProvider(
            gemini.GeminiLiveConfig(
                api_key="test", model=settings["model"], base_url=f"ws://127.0.0.1:{port}/live"
            )
        )
        media = _RealtimeMedia(
            provider=provider,
            voice="Aoede",
            model=settings["model"],
            transport=MockRealtimeTransport(),
            pipeline=None,
            aec=None,
            sample_rate=24000,
        )
        panel = InteractiveView()
        qtbot.addWidget(panel)
        clicks = []
        panel.submitted.connect(lambda *args: clicks.append(args))
        engine = Engine()
        engine.present_view = panel.present
        engine._session_settings = settings
        engine._register_callbacks(provider, media.transport)
        monkeypatch.setattr(engine, "_finalize_event_loop", AsyncMock())
        try:
            tools = await engine._setup_tools(settings)
            await engine._open_realtime_session(
                media,
                lambda: media,
                engine._compose_session_prompt(settings),
                tools,
                settings=settings,
                provider_config=None,
                skills=None,
            )
            engine._state = EngineState.ACTIVE
            panel.set_session(engine.state, typed=False)
            socket, setup = await connected
            declared = {
                f["name"]: f["parameters"]
                for group in setup["tools"]
                for f in group.get("functionDeclarations", [])
            }
            assert set(VIEW_TOOLS) <= declared.keys()
            assert "show_ui" in str(setup["systemInstruction"])
            assert "submit_label" in str(setup["systemInstruction"])
            for name in ("show_ui", "update_ui"):
                params = declared[name]
                assert "components" not in params.get("required", [])
                assert {"question", "options", "submit_label"} <= params["properties"].keys()
                node = declared[name]["properties"]["components"]["items"]
                fields = node["properties"]
                assert set(node["required"]) == {"kind", "id"}
                assert {"button", "choice_picker", "details", "tabs"} <= set(
                    fields["kind"]["enum"]
                )
                assert "label" in fields and "fields" in fields
                assert "child" in fields["tabs"]["items"]["properties"]
                assert "calendar" in fields["items"]["items"]["properties"]["icon"]["enum"]

            async def call(name, args):
                request = {"name": name, "id": name, "args": args}
                await socket.send(json.dumps({"toolCall": {"functionCalls": [request]}}))
                result = json.loads(await socket.recv())["toolResponse"]["functionResponses"][0]
                assert result["id"] == name
                return result["response"]

            async def submit(city):
                panel.findChild(QLineEdit).setText(city)
                panel.findChild(QPushButton, "viewSubmit").click()
                reply = engine.create_session_task(
                    engine.answer_view(*clicks[-1]), name="view_reply"
                )
                content = json.loads(await socket.recv())["clientContent"]
                turn = content["turns"][0]
                assert content["turnComplete"] and turn["role"] == "user"
                data = json.loads(turn["parts"][0]["text"].removeprefix("Form reply "))
                assert data["fields"]["city"] == city and data["button"] == "plan"
                assert not reply.done() and panel._progress.isVisibleTo(panel)
                return reply, data["revision"]

            await provider.send_audio(engine._session, b"\x00\x00")
            assert "audio" in json.loads(await socket.recv())["realtimeInput"]
            assert "revision 1" in str(await call("show_ui", FORM))
            reply, revision = await submit("Rome")
            update = {"revision": revision, "replace": True, **FORM}
            assert "revision 2" in str(await call("update_ui", update))
            await reply
            assert panel._progress.isHidden() and panel.immersive
            # A spoken answer alone must also release the panel's busy state.
            reply, revision = await submit("Paris")
            assert revision == 2
            engine._on_response_end(object())
            assert not reply.done()
            audio = {"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": "AAA="}}
            response = {"modelTurn": {"parts": [audio]}, "turnComplete": True}
            await socket.send(json.dumps({"serverContent": response}))
            await reply
            panel.finish_action(clicks[1][0])
            assert panel._progress.isHidden() and not panel.immersive
            await call("dismiss_ui", {"revision": 2})
            assert panel.isHidden()
        finally:
            await engine._cleanup()


class TripProvider(AIProvider):
    model_name = "test-trip"

    def __init__(self):
        self.calls = []
        self.preparing = asyncio.Event()
        self.resume = asyncio.Event()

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
            self.preparing.set()
            await self.resume.wait()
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
        assert panel._progress.isHidden() and panel._hint.isVisibleTo(panel)
        window._start_pending = False
        submit = panel.findChild(QPushButton, "viewSubmit")
        submit.click()
        assert panel._progress.isVisibleTo(panel) and not submit.isEnabled()
        await asyncio.wait_for(provider.preparing.wait(), 5)
        assert window._engine.state == EngineState.ACTIVE
        assert panel.immersive and panel._progress.isVisibleTo(panel)
        assert panel._progress.accessibleName() == "Preparing next step"
        assert panel._hint.isHidden() and panel._close.isEnabled()
        provider.resume.set()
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
        assert panel._progress.isHidden()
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
