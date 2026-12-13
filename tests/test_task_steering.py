"""Steering stays on one active task and never starts a replacement."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from roomkit.providers.ai import MockAIProvider

from roomkit_assistant import conversation_tasks as tasks
from roomkit_assistant.acp_agents import _ProjectConnection
from roomkit_assistant.acp_projects import ACPProject
from roomkit_assistant.conversations import Conversation, ConversationStore
from roomkit_assistant.engine import Engine
from roomkit_assistant.task_progress import TaskProgress, _Progress
from roomkit_assistant.task_steering import steer_task


@pytest.mark.parametrize("automated", [False, True])
async def test_followup_uses_the_activity_id_even_before_the_first_answer(
    qapp, monkeypatch, automated
):
    engine = Engine()
    engine._room_id = "work"
    store = ConversationStore()
    store.save(
        Conversation(
            id="work", title="Work", entries=[{"kind": "message", "role": "user", "text": "Hello"}]
        )
    )
    service = engine.conversation_tasks
    results = []
    service.completed.connect(lambda room, result: results.append((room, result)))
    paused, release = asyncio.Event(), asyncio.Event()

    class Worker(MockAIProvider):
        async def generate(self, context):
            paused.set()
            await release.wait()
            return await super().generate(context)

    provider = Worker(responses=["Initial answer.", "Updated."])
    monkeypatch.setattr(tasks, "create_ai_provider", lambda *a, **kw: provider)
    if automated:
        task_id = service.start_event(
            store, "work", "Summarize.", tasks.TaskEvent("Device", "New device")
        ).id
    else:
        task_id = service.start(store, "work", "Summarize.")
    args = {"task_id": task_id, "message": "Summarize in French"}
    try:
        await asyncio.wait_for(paused.wait(), 5)
        monkeypatch.setattr("roomkit.tools.context.current_tool_room_id", lambda: "home")
        assert "error" in json.loads(await engine._dispatch_tool_call("steer_task", args))
        monkeypatch.setattr("roomkit.tools.context.current_tool_room_id", lambda: "work")
        sent = json.loads(await engine._dispatch_tool_call("steer_task", args))
        assert sent == {"status": "queued", "task_id": task_id}
        release.set()
        async with asyncio.timeout(5):
            while service._running:
                await asyncio.sleep(0.01)
        assert len(provider.calls) == 2
        assert results == [("work", "Updated.")]
        assert sum(m.content == args["message"] for m in provider.calls[-1].messages) == 1
        late = json.loads(await engine._dispatch_tool_call("steer_task", args))
        assert late["status"] == "inactive" and not service._running
    finally:
        release.set()
        await engine.shutdown()


async def test_acp_requires_support_and_never_falls_back_to_a_prompt(tmp_path):
    peer = AsyncMock()
    hello = SimpleNamespace(
        agent_capabilities=SimpleNamespace(session_capabilities=None), field_meta={}
    )
    peer.initialize.return_value = hello
    worker = _ProjectConnection(peer, ACPProject("codex", "dev", str(tmp_path)), Mock())
    await worker.initialize(protocol_version=1)
    assert await worker.steer("child", "change") == "unsupported"
    hello.field_meta = {"steering": {"supported": True}}
    await worker.initialize(protocol_version=1)
    assert await worker.steer("child", "change") == "inactive"
    peer.ext_method.assert_not_awaited()
    for room in ("a", "b"):
        peer.new_session.return_value = SimpleNamespace(session_id=room, config_options=[])
        await worker.new_session(**{"roomkit.live/roomId": "child-" + room})
    peer.ext_method.return_value = {"outcome": "promptRequired"}
    assert await worker.steer("child-b", "change") == "inactive"
    assert peer.ext_method.await_args.args[1]["sessionId"] == "b"
    peer.ext_method.return_value = {}
    assert await worker.steer("child-a", "change") == "unconfirmed"
    assert peer.ext_method.await_args.args[1]["sessionId"] == "a"
    peer.prompt.assert_not_awaited()


async def test_only_one_target_and_no_retry_on_lost_acknowledgement(monkeypatch, caplog):
    progress = TaskProgress()
    progress._active["dev"] = _Progress(
        "dev", "work", "acp", "Build", child="c", channel="acp-dev"
    )
    engine = SimpleNamespace(
        in_call=False, _room_id="home", _task_progress=progress, _kit=AsyncMock(), _acp=AsyncMock()
    )
    monkeypatch.setattr("roomkit.tools.context.current_tool_room_id", lambda: engine._room_id)
    args = {"task_id": "dev", "message": "Use a controller"}
    assert json.loads(await steer_task(engine, args))["status"] == "inactive"
    engine._room_id = "work"
    for invalid in (
        {"message": "Use a controller"},
        {**args, "message": " "},
        {**args, "task_id": []},
    ):
        assert "error" in json.loads(await steer_task(engine, invalid))
    engine._acp.steer.assert_not_awaited()
    engine._acp.steer.side_effect = ConnectionError("private payload")
    response = await steer_task(engine, args)
    assert json.loads(response)["status"] == "unconfirmed"
    assert "private payload" not in response + caplog.text
    engine._acp.steer.assert_awaited_once_with("work", "dev", args["message"])
    engine._kit.steer.assert_not_awaited()
