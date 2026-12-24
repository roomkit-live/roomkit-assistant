"""App-owned tasks use real RoomKit delegation with a local model double."""

import asyncio
import json
from pathlib import Path

import pytest
from roomkit.channels import AIChannel
from roomkit.models import ChannelCategory
from roomkit.providers.ai import AIResponse, AIToolCall
from roomkit.providers.ai.mock import MockAIProvider

from roomkit_assistant import conversation_tasks as tasks
from roomkit_assistant.agent_hooks import register_agent_hooks
from roomkit_assistant.conversations import Conversation, ConversationStore
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.widgets.main_window import MainWindow


class WaitingModel(MockAIProvider):
    def __init__(self, *, ai_responses=None):
        super().__init__(responses=["Three decisions."], ai_responses=ai_responses)
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.closed = False

    async def generate(self, context):
        self.started.set()
        await self.release.wait()
        return await super().generate(context)

    async def close(self):
        self.closed = True


@pytest.fixture
async def window(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    for room in ("home", "work"):
        window._history.store.save(
            Conversation(
                id=room,
                title=room.title(),
                entries=[
                    {"kind": "message", "role": "user", "text": f"private to {room}"},
                    {"kind": "report", "text": "silent report"},
                ],
            )
        )
    window._history.select("work")
    window.show()
    yield window
    await window.shutdown()


@pytest.fixture
def worker(monkeypatch):
    provider = WaitingModel()
    monkeypatch.setattr(tasks, "create_ai_provider", lambda *a, **kw: provider)
    return provider


async def wait_for(check):
    async with asyncio.timeout(4):
        while not check():
            await asyncio.sleep(0.01)


def open_form(window):
    board = window._agent_activity
    board.open_activity()
    board.tasks_tab.click()
    board.new_task.click()
    assert board.form.isVisible()
    return board.form


async def test_badge_counts_only_unread_task_updates(window):
    from dataclasses import replace

    board = window._agent_activity
    first = tasks.ConversationTask("one", "home", "Home", "First")
    second = tasks.ConversationTask("two", "work", "Work", "Second", status="completed")
    board.update_task(first)
    board.update_task(second)
    assert board.tasks_tab.badge.text() == "2"
    board.open_activity()
    assert board.tasks_tab.badge.isVisible() and board.tasks_tab.badge.text() == "1"
    assert board.table.topLevelItem(0).font(0).bold()
    board.table.setCurrentItem(board.table.topLevelItem(0))
    assert board.tasks_tab.badge.isHidden()
    assert board.tasks_tab.accessibleName() == "Agent tasks"
    assert board.table.topLevelItemCount() == 2
    board.update_task(replace(first, steps=1))
    assert board.tasks_tab.badge.isHidden()
    board.events_tab.click()
    done = replace(first, status="completed", output="Result")
    board.update_task(done)
    board.update_task(done)
    assert board.tasks_tab.badge.text() == "1"
    board.tasks_tab.click()
    assert board.tasks_tab.badge.isVisible()
    board.table.setCurrentItem(board.table.topLevelItem(1))
    assert board.tasks_tab.badge.isHidden() and "Result" in board.detail.toPlainText()
    board.dismiss(immediate=True)
    board.open_activity()
    assert board.tasks_tab.badge.isHidden()


async def test_task_history_keeps_last_finishes_and_protects_active_work(window, qapp):
    from dataclasses import replace

    from roomkit_assistant.acp_agents import ACPPermission, ACPTask
    from roomkit_assistant.acp_projects import ACPProject

    board = window._agent_activity
    cancelled = []
    board.cancel_requested.connect(cancelled.append)
    active = tasks.ConversationTask("active", "home", "Home", "Still working")
    slow = replace(active, id="slow", instruction="Long task")
    project = ACPProject("roomkit-code", "dev", "/Users/test/dev")
    waiting = ACPTask("waiting", "work", "child", project, "Review")
    approval = ACPPermission(
        project, "Check changes", {}, asyncio.get_running_loop().create_future(), waiting
    )
    for task in (active, slow, waiting):
        board.update_task(task)
    window._engine.acp_permission.emit(approval)
    for index in range(84):
        status = ("completed", "failed", "cancelled")[index % 3]
        board.update_task(replace(active, id=str(index), status=status))
    assert board.table.topLevelItemCount() == 53
    assert "33" not in board._items and "34" in board._items
    result = replace(slow, status="completed", output="A late result")
    board.update_task(result)
    board.update_task(result)
    assert "34" not in board._items and "35" in board._items
    assert window._header._history.badge.text() == "52"
    board.open_activity()
    board.table.setCurrentItem(board._items["slow"])
    qapp.processEvents()
    assert board.dismiss_task.isVisible() and board.stop_task.isHidden()
    assert abs(board.dismiss_task.width() - board.new_task.width()) <= 1
    assert board.dismiss_task.height() == board.new_task.height()
    board.dismiss_task.click()
    assert "slow" not in board._items and "A late result" not in board.detail.toPlainText()
    board.table.setCurrentItem(board._items["waiting"])
    assert board.review.isVisible() and board.dismiss_task.isHidden()
    board.dismiss_all.click()
    assert set(board._items) == {"active", "waiting"}
    assert board.review.isVisible() and not approval.future.done()
    assert board.dismiss_all.isHidden() and board.tasks_tab.badge.isHidden()
    board.table.setCurrentItem(board._items["active"])
    assert board.stop_task.isVisible() and board.dismiss_task.isHidden()
    assert not cancelled and window._header._history.badge.isHidden()
    approval.future.cancel()
    await asyncio.sleep(0)


async def test_only_unread_task_opens_even_when_read_events_remain(window):
    from roomkit_assistant.event_sources import Observation

    board = window._agent_activity
    board.inbox.receive(Observation("desktop", "Download", "report.pdf", ""))
    board.update_task(tasks.ConversationTask("a", "home", "Home", "Old", status="failed"))
    board.open_activity()
    board.tasks_tab.click()
    board.dismiss(immediate=True)
    board.update_task(tasks.ConversationTask("b", "work", "Work", "New", status="completed"))
    board.open_activity()
    assert board.tasks_tab.isChecked() and board.table.currentItem().text(0) == "New"
    assert window._header._history.badge.isHidden()
    board.new_task.click()
    assert board.dismiss_all.isHidden() and board.dismiss_task.isHidden()


async def test_task_form_has_equal_sized_actions(window, qapp):
    form = open_form(window)
    qapp.processEvents()
    cancel, run = form.cancel.geometry(), form.run.geometry()
    assert abs(cancel.width() - run.width()) <= 1
    assert cancel.height() == run.height()
    assert cancel.right() < run.left() - 1


async def test_offline_task_from_activity_survives_window_close(window, worker):
    board = window._agent_activity
    window._controls._input.setPlainText("Draft in Work")
    form = open_form(window)
    assert form.room.currentData() == "work"
    assert not form.run.isEnabled() and not form.files.isChecked()
    form.room.setCurrentIndex(form.room.findData("home"))
    form.instruction.setPlainText("Summarize the decisions")
    form.run.click()
    assert not form.isVisible() and board.tasks.isVisible()
    assert board.stop_task.isVisible()
    assert board.table.currentItem().text(1) == "Home"
    assert board.table.currentItem().text(2) == "Working"
    await asyncio.wait_for(worker.started.wait(), 4)
    progress = window._engine._task_progress
    (current,) = progress.snapshot("home")["tasks"]
    assert current["kind"] == "manual" and current["status"] == "running"
    assert progress.snapshot("work", current["task_id"])["tasks"] == []
    window.close()
    worker.release.set()
    await wait_for(lambda: board.table.currentItem().text(2) == "Completed")
    assert worker.closed and len(worker.calls) == 1
    prompt = str(worker.calls[0])
    assert "private to home" in prompt and "Summarize the decisions" in prompt
    assert "private to work" not in prompt and "silent report" not in prompt
    assert not worker.calls[0].tools
    assert not window.isVisible()
    assert window._history.current.id == "work"
    assert window._controls._input.toPlainText() == "Draft in Work"
    assert "Three decisions." not in str(window._chat.snapshot())
    assert ConversationStore().get("home").entries[-1]["text"] == "Three decisions."
    assert "Three decisions." in board.detail.toPlainText()
    (done,) = progress.snapshot("home")["tasks"]
    assert done["status"] == "completed" and "Three decisions." not in str(done)
    engine = window._engine
    assert engine.state == EngineState.IDLE and engine._session_kit is None
    children = await engine._kit.store.find_rooms(metadata_filter={"parent_room_id": "home"})
    assert len(children) == 1
    assert not engine._kit.get_channel(children[0].metadata["task_agent_id"])


def mock_voice(engine, monkeypatch, model, request="Hello"):
    from unittest.mock import AsyncMock

    from roomkit.voice.backends import MockVoiceBackend
    from roomkit.voice.pipeline import AudioPipelineConfig, MockVADProvider
    from roomkit.voice.stt import MockSTTProvider
    from roomkit.voice.tts import MockTTSProvider
    from vc_harness import utterance

    monkeypatch.setattr(engine, "_finalize_event_loop", AsyncMock())
    monkeypatch.setattr("roomkit_assistant.engine_vc.create_ai_provider", lambda *a: model)
    monkeypatch.setattr(
        "roomkit_assistant.engine_vc.build_audio_processing", lambda *a: (None, None)
    )
    monkeypatch.setattr(engine, "_build_tts", AsyncMock(return_value=(MockTTSProvider(), 16000)))
    monkeypatch.setattr(
        engine,
        "_build_stt",
        AsyncMock(return_value=(MockSTTProvider(transcripts=[request]), "local")),
    )
    monkeypatch.setattr(engine, "_build_vc_backend", lambda *a: MockVoiceBackend())
    monkeypatch.setattr(MockVoiceBackend, "start_listening", AsyncMock(), raising=False)
    monkeypatch.setattr(MockVoiceBackend, "stop_listening", AsyncMock(), raising=False)
    pipeline = AudioPipelineConfig(vad=MockVADProvider(events=utterance()))
    monkeypatch.setattr(engine, "_build_vc_pipeline", AsyncMock(return_value=pipeline))
    return {
        **load_settings(),
        "conversation_mode": "voice_channel",
        "vc_llm_provider": "anthropic",
        "vc_background": True,
        "tool_search_mode": "on",
    }


async def test_first_voice_request_survives_hangup_in_the_original_room(
    window, worker, monkeypatch
):
    from roomkit.voice import AudioFrame

    engine = window._engine
    history = window._history
    history.new()
    request = "Summarize the meeting after I hang up."
    model = MockAIProvider(
        streaming=True,
        ai_responses=[
            AIResponse(
                content="",
                tool_calls=[
                    AIToolCall(
                        id="delegate",
                        name="start_conversation_task",
                        arguments={"task": "Summarize the decisions."},
                    )
                ],
            ),
            AIResponse(content="On it."),
        ],
    )
    settings = mock_voice(engine, monkeypatch, model, request)
    room, _ = history.prepare(settings)
    await engine.start(settings, conversation_id=room)
    assert engine.state == EngineState.ACTIVE
    assert not history.store.get(room)
    for _ in range(3):
        frame = AudioFrame(data=b"\x01\x00" * 160, sample_rate=16000)
        await engine._backend.simulate_audio_received(engine._session, frame)
    await asyncio.wait_for(worker.started.wait(), 4)
    await wait_for(lambda: len(model.calls) == 2)
    assert "start_conversation_task" in {tool.name for tool in model.calls[0].tools}
    assert "start_conversation_task" in model.calls[0].system_prompt
    (running,) = engine._task_progress.snapshot(room)["tasks"]
    assert running["kind"] == "voice" and running["status"] == "running"
    task_id = running["task_id"]
    assert task_id in str(model.calls[1].messages)
    assert not engine._background_tasks
    assert history.store.get(room).entries[0]["text"] == request

    await engine.stop()
    assert not worker.closed and engine._kit.get_channel("ai") is None
    history.select("home")
    await engine.start(settings, conversation_id="home")
    assert engine.state == EngineState.ACTIVE
    assert engine._task_progress.snapshot("home")["tasks"] == []
    worker.release.set()
    await wait_for(lambda: not engine.conversation_tasks._running)
    assert worker.closed and len(worker.calls) == 1
    assert request in str(worker.calls[0]) and not worker.calls[0].tools
    assert len(model.calls) == 2 and engine.state == EngineState.ACTIVE
    assert "Three decisions." not in str(window._chat.snapshot())
    assert window._agent_activity._items[task_id].text(2) == "Completed"
    (finished,) = engine._task_progress.snapshot(room)["tasks"]
    assert finished["status"] == "completed"
    saved = history.store.get(room)
    assert [e.get("text") for e in saved.entries].count("Three decisions.") == 1
    events = await engine._kit.store.list_events(room)
    assert [e.metadata.get("conversation_task") for e in events].count(task_id) == 1
    assert engine._kit.get_channel(task_id) is None


@pytest.mark.parametrize("full_screen", [False, True])
async def test_stop_one_of_two_voice_tasks_after_hangup(window, monkeypatch, full_screen):
    from roomkit.tools.context import tool_turn_context

    engine = window._engine
    board = window._agent_activity
    first, second = WaitingModel(), WaitingModel()
    workers = iter([first, second])
    monkeypatch.setattr(tasks, "create_ai_provider", lambda *a, **kw: next(workers))
    await engine.start(mock_voice(engine, monkeypatch, MockAIProvider()), conversation_id="work")
    with tool_turn_context(room_id="work"):
        ids = []
        for task in ("Write the report", "Summarize the decisions"):
            result = await engine._dispatch_tool_call("start_conversation_task", {"task": task})
            ids.append(json.loads(result)["task_id"])
    await wait_for(lambda: first.started.is_set() and second.started.is_set())
    await engine.stop()
    if full_screen:
        window._header.assistant.click()
        deck = window.assistant_mode.home.carousel
        assert deck.isVisible() and list(deck.cards) == ids
        assert deck.cards[ids[0]].action.text() == "Stop"
        deck.cards[ids[0]].action.click()
    else:
        board.open_activity()
        board.table.setCurrentItem(board._items[ids[0]])
        board.stop_task.click()
    await wait_for(lambda: board._items[ids[0]].text(2) == "Cancelled")
    assert first.closed and not second.closed
    second.release.set()
    await wait_for(lambda: board._items[ids[1]].text(2) == "Completed")
    if full_screen:
        assert "Cancelled" in deck.cards[ids[0]].accessibleName()
        assert "Three decisions." in deck.cards[ids[1]].accessibleName()
    assert window._history.store.get("work").entries[-1]["text"] == "Three decisions."
    assert not engine.conversation_tasks._running


@pytest.mark.parametrize("source", ["files", "web"])
async def test_voice_task_keeps_its_model_and_only_the_requested_tools(
    window, monkeypatch, source
):
    from unittest.mock import AsyncMock

    from roomkit.tools.context import tool_turn_context

    engine = window._engine
    folder = Path.home() / "Downloads"
    folder.mkdir(parents=True)
    note = folder / "minutes.txt"
    note.write_text("MeetingDecision42")
    web = AsyncMock(return_value="WebResult42")
    monkeypatch.setattr(tasks.WebTools, "call", web)
    if source == "files":
        tool = AIToolCall(id="read", name="read", arguments={"path": str(note)})
    else:
        tool = AIToolCall(id="fetch", name="web_fetch", arguments={"url": "https://example.org"})
    worker = WaitingModel(
        ai_responses=[AIResponse(content="", tool_calls=[tool]), AIResponse(content="Finished.")]
    )
    requested = []

    def create(name, settings, *, role):
        requested.append((name, role, settings["vc_openai_model"]))
        return worker

    monkeypatch.setattr(tasks, "create_ai_provider", create)
    monkeypatch.setattr(
        "roomkit_assistant.providers.create_ai_provider", lambda *a, **kw: MockAIProvider()
    )
    settings = {
        **mock_voice(engine, monkeypatch, MockAIProvider()),
        "vc_background_model": "openai",
        "vc_background_openai_model": "voice-worker",
        "task_llm_provider": "anthropic",
        "disabled_tools": '["web_search", "list", "pdf_read"]',
    }
    await engine.start(settings, conversation_id="work")
    with tool_turn_context(room_id="work"):
        answer = await engine._dispatch_tool_call(
            "start_conversation_task", {"task": "Summarize", "source": source}
        )
    assert json.loads(answer)["status"] == "started"
    await engine.stop()
    worker.release.set()
    await wait_for(lambda: not engine.conversation_tasks._running)
    assert requested == [("openai", "background", "voice-worker")]
    assert {t.name for t in worker.calls[0].tools} - {"read_stored_result"} == {tool.name}
    expected = "MeetingDecision42" if source == "files" else "WebResult42"
    assert expected in str(worker.calls[1].messages)
    assert web.await_count == (source == "web")
    (finished,) = engine._task_progress.snapshot("work")["tasks"]
    assert finished["steps"] == 1 and finished["status"] == "completed"
    assert window._history.store.get("work").entries[-1]["text"] == "Finished."


async def test_voice_task_is_limited_to_the_calling_personal_session(window, monkeypatch):
    from types import SimpleNamespace

    from roomkit.tools.context import tool_turn_context

    engine = window._engine
    settings = mock_voice(engine, monkeypatch, MockAIProvider())
    name = "start_conversation_task"
    tools = await engine._setup_tools(settings)
    assert name in {t["name"] for t in tools.builtin}
    child = SimpleNamespace(room=SimpleNamespace(metadata={"task_id": "child"}))
    assert name not in {t.name for t in (await tools.turn_config()(None, child)).tools}
    for change in (
        {"conversation_memory": False},
        {"vc_background": False},
        {"conversation_mode": "realtime"},
        {"disabled_tools": json.dumps([name])},
        {"vc_llm_provider": "local", "vc_local_tools": False},
    ):
        config = {**settings, **change}
        assert name not in engine._compose_session_prompt(config)
        assert name not in {t["name"] for t in (await engine._setup_tools(config)).builtin}

    await engine.start(settings, conversation_id="work")
    assert engine.state == EngineState.ACTIVE

    async def refused(room="work", **args):
        with tool_turn_context(room_id=room):
            result = await engine._dispatch_tool_call(name, {"task": "Review", **args})
            assert "error" in json.loads(result)

    await refused("home")
    await refused(None)
    await refused(task=" ")
    await refused(source="desktop")
    await refused(source="files")  # no allowed folders exist
    for field, value in (
        ("_call_apps", ["call"]),
        ("_event_started", True),
        ("_text_request", "Hi"),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(engine, field, value)
            assert not engine.voice_task_tool.available(settings)
            await refused()
    window._history.current.persistent = False
    await refused()
    await engine.stop()
    await refused()
    assert not engine._task_progress.has_tasks("work")


@pytest.mark.parametrize("action", ["stop", "delete", "disable", "quit"])
async def test_interrupt_while_working_suppresses_late_delivery(window, worker, action):
    board = window._agent_activity
    service = window._engine.conversation_tasks
    answers = []
    service.completed.connect(lambda *args: answers.append(args))
    form = open_form(window)
    form.room.setCurrentIndex(form.room.findData("home"))
    form.instruction.setPlainText("Do some work")
    form.run.click()
    await asyncio.wait_for(worker.started.wait(), 4)
    if action == "stop":
        board.stop_task.click()
    elif action == "delete":
        await window._history._delete("home")
    elif action == "disable":
        save_settings({"conversation_memory": False})
        window.settings_saved.emit()
    else:
        await window.shutdown()
    await wait_for(lambda: not service._running)
    assert not answers and worker.closed
    if action == "delete":
        assert not window._history.store.get("home") and not board.table.topLevelItemCount()
        assert not await window._engine._kit.store.find_rooms()
    else:
        assert board.table.currentItem().text(2) == "Cancelled"
        assert not board.stop_task.isVisible()


async def test_worker_does_not_wake_attached_agent_or_count_as_live_work(window, worker):
    engine = window._engine
    kit = await engine.event_kit()
    await kit.create_room(room_id="work")
    foreground = MockAIProvider()
    kit.register_channel(AIChannel("ai", provider=foreground))
    await kit.attach_channel("work", "ai", category=ChannelCategory.INTELLIGENCE)
    register_agent_hooks(kit, engine)
    service = engine.conversation_tasks
    service.start(window._history.store, "work", "Task while another model is attached")
    await asyncio.wait_for(worker.started.wait(), 4)
    assert not engine._background_tasks
    worker.release.set()
    await wait_for(lambda: not service._running)
    assert window._chat.snapshot()[-1]["text"] == "Three decisions."
    assert not foreground.calls and not engine._background_tasks
    assert await kit.store.get_binding("work", "ai")


@pytest.mark.parametrize("background", [False, True])
async def test_manual_and_automated_tasks_follow_chat_independently_of_voice(
    window, monkeypatch, background
):
    save_settings(
        {
            "vc_background": background,
            "vc_background_model": "anthropic",
            "vc_background_anthropic_model": "claude-sonnet-5-5",
            "vc_llm_provider": "anthropic",
            "vc_anthropic_model": "voice-model",
            "text_llm_provider": "chatgpt",
            "text_chatgpt_model": "gpt-6.2-sol",
        }
    )
    requested = []

    def create(name, settings, *, role):
        requested.append((role, name, settings[f"vc_{name}_model"]))
        return MockAIProvider(responses=["Done."])

    monkeypatch.setattr(tasks, "create_ai_provider", create)
    service = window._engine.conversation_tasks
    form = open_form(window)
    assert "gpt-6.2-sol" in form.hint.text()
    form.instruction.setPlainText("Answer manually")
    form.run.click()
    await wait_for(lambda: not service._running)
    event = tasks.TaskEvent("New device", "A device appeared.")

    async def trigger():
        service.start_event(window._history.store, "home", "Describe the device", event)
        await wait_for(lambda: not service._running)

    await trigger()
    save_settings({"task_llm_provider": "openai", "task_openai_model": "written-model"})
    await trigger()
    save_settings({"task_llm_provider": ""})
    await trigger()
    save_settings({"text_llm_provider": ""})
    await trigger()
    assert requested == [
        ("text", "chatgpt", "gpt-6.2-sol"),
        ("text", "chatgpt", "gpt-6.2-sol"),
        ("task", "openai", "written-model"),
        ("text", "chatgpt", "gpt-6.2-sol"),
        ("conversation", "anthropic", "voice-model"),
    ]


@pytest.mark.parametrize("name", ["read", "pdf_read"])
async def test_opt_in_read_tools_only_and_selected_task_model(window, monkeypatch, name):
    folder = Path.home() / "Downloads"
    folder.mkdir(parents=True)
    if name == "pdf_read":
        from PySide6.QtGui import QPainter, QPdfWriter

        note = folder / "demo.pdf"
        pdf = QPdfWriter(str(note))
        painter = QPainter(pdf)
        painter.drawText(240, 240, "Invoice4718")
        painter.end()
        del pdf
    else:
        note = folder / "demo.txt"
        note.write_text("Invoice4718")
    save_settings({"task_llm_provider": "openai", "disabled_tools": '["list"]'})
    provider = MockAIProvider(
        ai_responses=[
            AIResponse(
                content="",
                tool_calls=[AIToolCall(id="read", name=name, arguments={"path": str(note)})],
            ),
            AIResponse(content="Read the file."),
        ]
    )
    requested = []

    def create(name, settings, *, role):
        requested.append((name, role))
        return provider

    monkeypatch.setattr(tasks, "create_ai_provider", create)
    service = window._engine.conversation_tasks
    form = open_form(window)
    form.files.setChecked(True)
    form.instruction.setPlainText(f"Read {note.name}")
    form.run.click()
    await wait_for(lambda: not service._running)
    assert requested == [("openai", "task")]
    assert {t.name for t in provider.calls[0].tools} - {"read_stored_result"} == {
        "read",
        "pdf_read",
    }
    assert "Invoice4718" in str(provider.calls[1].messages)
    assert window._history.store.get("work").entries[-1]["text"] == "Read the file."


async def test_unavailable_model_and_private_destination(window, monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("secret in a provider failure")

    monkeypatch.setattr(tasks, "create_ai_provider", fail)
    board = window._agent_activity
    service = window._engine.conversation_tasks
    store = window._history.store
    service.start(store, "work", "Get ready")
    await wait_for(lambda: not service._running)
    assert board.table.currentItem().text(2) == "Failed"
    assert "Settings → Conversation → Tasks" in board.detail.toPlainText()
    assert "secret" not in board.detail.toPlainText()
    assert len(store.get("work").entries) == 2
    with pytest.raises(ValueError):
        service.start(store, "unknown", "Hello")
    save_settings({"conversation_memory": False})
    with pytest.raises(ValueError):
        service.start(store, "work", "Hello")
    form = open_form(window)
    form.instruction.setPlainText("Private")
    assert not form.run.isEnabled() and "Remember conversations" in form.error.text()


async def test_next_turn_in_open_text_session_sees_the_result_once(window, worker, monkeypatch):
    from unittest.mock import AsyncMock

    from roomkit_assistant.toolset import ToolSet

    engine = window._engine
    foreground = MockAIProvider(responses=["First reply", "Second reply"])
    monkeypatch.setattr("roomkit_assistant.engine_text.text_chat_unavailable", lambda _: "")
    monkeypatch.setattr(
        "roomkit_assistant.engine_text.create_ai_provider", lambda *a, **kw: foreground
    )
    monkeypatch.setattr(
        engine, "_load_conversation_tools", AsyncMock(return_value=(ToolSet([], [], []), None))
    )
    monkeypatch.setattr(engine, "_finalize_event_loop", AsyncMock())
    settings = load_settings()
    await engine.start(settings, text="Hello", conversation_id="work")
    assert engine.state == EngineState.READY
    service = engine.conversation_tasks
    service.start(window._history.store, "work", "Do some work")
    worker.release.set()
    await wait_for(lambda: not service._running)
    assert len(foreground.calls) == 1 and engine.state == EngineState.READY
    await engine.start(settings, text="Use the result", conversation_id="work")
    assert len(foreground.calls) == 2
    context = foreground.calls[-1].messages
    assert [m.role for m in context if m.content == "Three decisions."] == ["assistant"]


async def test_concurrent_tasks_in_fresh_room_finish_independently(window, monkeypatch):
    first = WaitingModel()
    second = MockAIProvider(responses=["Another answer"])
    providers = iter([first, second])
    monkeypatch.setattr(tasks, "create_ai_provider", lambda *a, **kw: next(providers))
    service = window._engine.conversation_tasks
    store = window._history.store
    one = service.start(store, "home", "First")
    two = service.start(store, "home", "Second")
    await asyncio.wait_for(first.started.wait(), 4)
    await wait_for(lambda: two not in service._running)
    assert one in service._running
    assert store.get("home").entries[-1]["text"] == "Another answer"
    first.release.set()
    await wait_for(lambda: not service._running)
    assert [e["text"] for e in store.get("home").entries[-2:]] == [
        "Another answer",
        "Three decisions.",
    ]
    assert len(window._agent_activity._items) == 2


async def test_cancel_before_first_step_never_creates_a_room(window, worker):
    service = window._engine.conversation_tasks
    task_id = service.start(window._history.store, "work", "Stop immediately")
    service.cancel(task_id)
    await wait_for(lambda: not service._running)
    assert not worker.started.is_set() and window._engine._kit is None
    assert window._agent_activity.table.currentItem().text(2) == "Cancelled"


async def test_switching_from_target_room_while_task_runs_does_not_redirect_it(window, worker):
    service = window._engine.conversation_tasks
    service.start(window._history.store, "work", "Prepare an answer")
    await asyncio.wait_for(worker.started.wait(), 4)
    window._history.select("home")
    window._controls._input.setPlainText("Keep this")
    worker.release.set()
    await wait_for(lambda: not service._running)
    assert window._history.current.id == "home"
    assert window._controls._input.toPlainText() == "Keep this"
    assert "Three decisions." not in str(window._chat.snapshot())
    assert window._history.store.get("work").entries[-1]["text"] == "Three decisions."


async def test_replacing_kit_drains_only_work_using_old_store(window, worker):
    engine = window._engine
    service = engine.conversation_tasks
    service.start(window._history.store, "home", "Wait while settings change")
    await asyncio.wait_for(worker.started.wait(), 4)
    old = engine._kit
    from roomkit import RoomKit

    await asyncio.wait_for(engine._app_kit(RoomKit, {"conversation_memory": False}), 4)
    assert engine._kit is not old and not service._running and worker.closed
    assert window._agent_activity.table.currentItem().text(2) == "Cancelled"


async def test_new_destination_starts_only_on_run_and_keeps_current_chat(window, worker):
    history = window._history
    board = window._agent_activity
    window._controls._input.setPlainText("Draft in Work")
    form = open_form(window)
    assert form.room.currentData() == "work"
    assert form.room.itemText(0) == "New conversation"
    form.room.setCurrentIndex(0)
    assert "recent messages" not in form.hint.text()
    form.instruction.setPlainText("Do not start")
    form.cancel.click()
    assert {thread.id for thread in history.store.list()} == {"work", "home"}
    assert not worker.started.is_set()

    board.new_task.click()
    form.room.setCurrentIndex(0)
    instruction = "Plan a garden"
    form.instruction.setPlainText(instruction)
    form.run.click()
    await asyncio.wait_for(worker.started.wait(), 4)
    item = board.table.currentItem()
    assert item.text(1) == instruction
    created = next(c for c in history.store.list() if c.id not in ("work", "home"))
    assert created.title == instruction
    assert history.store.get(created.id).entries == [
        {"kind": "message", "role": "user", "text": instruction}
    ]
    worker.release.set()
    await wait_for(lambda: not window._engine.conversation_tasks._running)
    assert item.text(2) == "Completed"
    assert history.current.id == "work"
    assert window._controls._input.toPlainText() == "Draft in Work"
    assert "Three decisions." not in str(window._chat.snapshot())
    assert len(worker.calls) == 1
    assert "private to" not in str(worker.calls[0])
    assert instruction not in worker.calls[0].system_prompt
    assert [m.content for m in worker.calls[0].messages] == [instruction]
    expected = [("user", instruction), ("assistant", "Three decisions.")]
    entries = ConversationStore().get(created.id).entries
    assert [(e["role"], e["text"]) for e in entries] == expected
    events = await window._engine._kit.store.get_conversation(created.id)
    assert [(e.metadata["role"], e.content.body) for e in events] == expected


async def test_can_start_from_empty_history(qtbot, worker):
    app = MainWindow()
    qtbot.addWidget(app)
    app.show()
    try:
        form = open_form(app)
        assert form.room.count() == 1 and form.room.currentText() == "New conversation"
        assert not form.error.text() and not form.run.isEnabled()
        form.instruction.setPlainText("First task")
        assert form.run.isEnabled() and not app._history.store.list()
        worker.release.set()
        form.run.click()
        await wait_for(lambda: not app._engine.conversation_tasks._running)
        (thread,) = app._history.store.list()
        assert thread.title == "First task"
        assert app._history.current is None
        app._agent_activity.dismiss(immediate=True)
        app._history.select(thread.id)
        assert [e["text"] for e in app._chat.snapshot()] == ["First task", "Three decisions."]
    finally:
        await app.shutdown()


async def test_new_target_checks_memory_and_instruction_before_saving(window):
    service = window._engine.conversation_tasks
    store = window._history.store
    with pytest.raises(ValueError):
        service.start(store, None, "   ")
    save_settings({"conversation_memory": False})
    with pytest.raises(ValueError):
        service.start(store, None, "Private")
    assert {c.id for c in store.list()} == {"work", "home"}


async def test_event_reader_cannot_be_redirected_to_another_file(window, monkeypatch):
    folder = Path.home().resolve() / "Downloads"
    folder.mkdir(parents=True)
    selected = folder / "event.txt"
    selected.write_text("Arrival4718")
    other = folder / "different.txt"
    other.write_text("Other4718")
    provider = MockAIProvider(
        ai_responses=[
            AIResponse(
                content="",
                tool_calls=[AIToolCall(id="r", name="read", arguments={"path": str(other)})],
            ),
            AIResponse(content="", tool_calls=[AIToolCall(id="r2", name="read")]),
            AIResponse(content="Done."),
        ]
    )
    monkeypatch.setattr(tasks, "create_ai_provider", lambda *a, **kw: provider)
    service = window._engine.conversation_tasks
    event = tasks.TaskEvent("New file", selected.name, selected)
    service.start_event(window._history.store, "work", "Read the incoming file.", event)
    await wait_for(lambda: not service._running)
    assert "Other4718" not in str(provider.calls)
    assert "refused" in str(provider.calls[1].messages)
    assert "Arrival4718" in str(provider.calls[2].messages)
    assert "list" not in {t.name for t in provider.calls[0].tools}
    (item,) = window._engine._task_progress.snapshot("work")["tasks"]
    assert item["kind"] == "automation" and item["recent_actions"] == ["read a file"]
    assert "Arrival4718" not in str(item) and selected.name not in str(item)


@pytest.mark.parametrize("outside", [True, False])
async def test_watching_a_folder_does_not_grant_file_tool_permissions(window, worker, outside):
    folder = Path.home().resolve() / "Downloads"
    folder.mkdir(parents=True)
    if outside:
        folder = folder.parent
    else:
        save_settings({"disabled_tools": '["read"]'})
    path = folder / "event.txt"
    path.write_text("never shared")
    service = window._engine.conversation_tasks
    event = tasks.TaskEvent("New file", path.name, path)
    service.start_event(window._history.store, "home", "Read the event file", event)
    await wait_for(lambda: not service._running)
    assert not worker.started.is_set()
    assert window._agent_activity.table.currentItem().text(2) == "Failed"
    assert len(window._history.store.get("home").entries) == 2


async def test_written_task_uses_threads_agent_and_waits_in_activity(window, monkeypatch):
    from roomkit_assistant.agent_profiles import (
        AgentLibrary,
        AgentProfile,
        ToolPermissions,
        ToolRule,
    )

    profile = AgentProfile(
        id="a" * 32,
        name="Jack",
        tools=("read", "list", "pdf_read"),
        permissions=ToolPermissions(rules={"read": ToolRule(autonomous="ask")}),
    )
    library = AgentLibrary(profiles=(*AgentLibrary().profiles, profile))
    save_settings({"agent_profiles": library.model_dump_json(), "task_llm_provider": "openai"})
    store = window._history.store
    thread = store.get("work")
    thread.profile_id = profile.id
    store.save(thread)
    folder = Path.home() / "Downloads"
    folder.mkdir(parents=True)
    note = folder / "note.txt"
    note.write_text("RoomKit4718")
    provider = MockAIProvider(
        ai_responses=[
            AIResponse(
                content="",
                tool_calls=[AIToolCall(id="read", name="read", arguments={"path": str(note)})],
            ),
            AIResponse(content="Done."),
        ]
    )
    monkeypatch.setattr(tasks, "create_ai_provider", lambda *a, **kw: provider)
    service = window._engine.conversation_tasks
    service.start(store, "work", "Read note.txt", files=True)
    board = window._agent_activity
    await wait_for(lambda: board._waiting)
    assert {tool.name for tool in provider.calls[0].tools} - {"read_stored_result"} == {"read"}
    assert len(provider.calls) == 1
    assert json.loads(board._waiting[0].message) == {"path": str(note)}
    board._waiting[0].answer("ALLOW_ONCE")
    await wait_for(lambda: not service._running)
    assert "RoomKit4718" in str(provider.calls[1].messages)
    assert not board._waiting
