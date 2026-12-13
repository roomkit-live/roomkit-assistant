"""Check work on request and send instructions only to the intended running task."""

import asyncio
import json
from types import SimpleNamespace

from roomkit import ChannelCategory, InboundMessage, RoomKit, TextContent, WebSocketChannel
from roomkit.channels import AIChannel
from roomkit.providers.ai import AIResponse, AITool, AIToolCall, MockAIProvider
from roomkit.tasks import post_task_progress
from vc_harness import until

from roomkit_assistant.conversation_tasks import ConversationTask
from roomkit_assistant.engine import Engine
from roomkit_assistant.task_progress import TaskProgress, _Progress


async def test_text_turn_can_follow_background_work_without_an_acp_project(qapp):
    engine = Engine()
    settings = {"conversation_memory": False, "vc_background": True}
    tools = await engine._setup_tools(settings)
    assert "task_progress" in engine._compose_session_prompt(settings)
    room = engine._room_id
    session, _ = await engine._attach_session(RoomKit, settings)
    kit = session.kit
    paused, release = asyncio.Event(), asyncio.Event()

    async def work(name, arguments):
        if name == "verify":
            await post_task_progress(kit, "Checked two references")
            paused.set()
            await release.wait()
        return "private tool output"

    worker = MockAIProvider(
        ai_responses=[
            AIResponse(content="", tool_calls=[AIToolCall(id="1", name="search")]),
            AIResponse(content="", tool_calls=[AIToolCall(id="2", name="verify")]),
            AIResponse(content="Done."),
        ]
    )
    replies = [
        AIResponse(content="", tool_calls=[AIToolCall(id="3", name="task_progress")]),
        AIResponse(content="Checking the sources."),
    ]
    model = MockAIProvider(ai_responses=replies)
    try:
        session.register_channel(WebSocketChannel("text"))
        ai = AIChannel(
            "ai",
            provider=model,
            config_provider=engine._conversation_turn_config(tools),
            tool_handler=engine._handle_tool_call,
            **tools.channel_options(),
        )
        session.register_channel(ai)
        session.register_channel(
            AIChannel(
                "background",
                provider=worker,
                tool_handler=work,
                tools=[
                    AITool(name=name, description=name, parameters={"type": "object"})
                    for name in ("search", "verify")
                ],
            )
        )
        session.setup_background(ai, worker="background", hand_back="post")
        await kit.create_room(room_id=room)
        await kit.attach_channel(room, "text")
        await kit.attach_channel(room, "ai", category=ChannelCategory.INTELLIGENCE)
        task = await kit.start_task(room, "ai", "Check the references")
        await asyncio.wait_for(paused.wait(), 4)
        await until(lambda: engine._task_progress.snapshot(room)["tasks"][0].get("worker_update"))
        await kit.process_inbound(
            InboundMessage(
                channel_id="text", sender_id="user", content=TextContent(body="Update?")
            ),
            room_id=room,
        )
        assert "task_progress" in {tool.name for tool in model.calls[0].tools}
        report = str(model.calls[1].messages)
        assert "recent_actions" in report and "search" in report and "verify" in report
        assert "active_tools" in report
        assert "Checked two references" in report
        assert "private tool output" not in report
        assert len(worker.calls) == 2
        assert "steer_task" in {tool.name for tool in model.calls[0].tools}
        instruction = "Include sources in French too."
        replies.extend(
            [
                AIResponse(
                    content="",
                    tool_calls=[
                        AIToolCall(
                            id="4",
                            name="steer_task",
                            arguments={"task_id": task.id, "message": instruction},
                        )
                    ],
                ),
                AIResponse(content="Queued."),
            ]
        )
        await kit.process_inbound(
            InboundMessage(
                channel_id="text", sender_id="user", content=TextContent(body=instruction)
            ),
            room_id=room,
        )
        assert "queued" in str(model.calls[3].messages)
        release.set()
        await task.wait(timeout=4)
        assert sum(m.content == instruction for m in worker.calls[-1].messages) == 1
        await until(
            lambda: engine._task_progress.snapshot(room)["tasks"][0]["status"] == "completed"
        )
        (done,) = engine._task_progress.snapshot(room, task.id)["tasks"]
        assert done["kind"] == "background" and done["steps"] == 2
        assert "active_tools" not in done
    finally:
        release.set()
        await engine._cleanup()
        await engine.shutdown()


async def test_tool_is_scoped_to_the_active_personal_room_and_can_be_disabled(qapp, monkeypatch):
    engine = Engine()
    room = engine._room_id
    try:
        settings = {"conversation_memory": True}
        tools = await engine._setup_tools(settings)
        context = SimpleNamespace(room=SimpleNamespace(metadata={"task_id": "child"}))
        child = await tools.turn_config()(None, context)
        controls = {"task_progress", "steer_task"}
        assert controls.isdisjoint(tool.name for tool in child.tools)
        engine._task_progress.conversation(ConversationTask("abc", room, "Home", "Private task"))
        call = engine._dispatch_tool_call
        monkeypatch.setattr("roomkit.tools.context.current_tool_room_id", lambda: "another")
        assert "error" in json.loads(await call("task_progress", {}))
        monkeypatch.setattr("roomkit.tools.context.current_tool_room_id", lambda: room)
        assert "Private task" in await call("task_progress", {})
        assert not json.loads(await call("task_progress", {"task_id": "other"}))["tasks"]
        assert "error" in json.loads(await call("task_progress", {"task_id": []}))
        args = {"task_id": "abc", "message": "Add a summary"}
        off = await engine._setup_tools({**settings, "disabled_tools": json.dumps(list(controls))})
        assert controls.isdisjoint(tool["name"] for tool in off.builtin)
        assert "error" in json.loads(await call("task_progress", {}))
        assert "error" in json.loads(await call("steer_task", args))
        engine._call_apps = ["call"]
        joined = await engine._setup_tools(settings)
        assert controls.isdisjoint(tool["name"] for tool in joined.builtin)
        assert "error" in json.loads(await call("task_progress", {}))
        assert "error" in json.loads(await call("steer_task", args))
    finally:
        await engine.shutdown()


def test_task_history_is_bounded_and_never_evicts_running_work():
    progress = TaskProgress()
    progress.conversation(ConversationTask("active", "home", "Home", "Running"))
    for i in range(55):
        progress.conversation(ConversationTask(str(i), "home", "Home", "Done", status="completed"))
    result = progress.snapshot("home")
    assert result["more_tasks"] and len(result["tasks"]) == 10
    assert result["tasks"][0]["task_id"] == "active"
    assert not progress.snapshot("home", "0")["tasks"]
    assert progress.snapshot("home", "6")["tasks"]
    progress.forget("home")
    assert [item["task_id"] for item in progress.snapshot("home")["tasks"]] == ["active"]


async def test_child_updates_keep_only_public_summaries_and_the_latest_plan():
    item = _Progress("id", "home", "acp", "Review", child="child")

    async def emit(kind, data, room="child"):
        await item.observe(SimpleNamespace(type=kind, data=data, room_id=room))

    await emit("thinking_delta", {"thinking": "private reasoning"})
    await emit("text_delta", {"text": "private draft"})
    await emit("tool_call_start", {"tool_calls": [{"id": "1", "name": "other"}]}, "elsewhere")
    await emit(
        "tool_call_start",
        {
            "tool_calls": [
                {"id": "2", "name": "Read file '/private/docs/README.md'"},
                {"id": "3", "name": "echo private", "arguments": {"key": "private"}},
            ]
        },
    )
    await emit(
        "custom",
        {
            "type": "acp_plan_update",
            "update": {
                "plan": {"entries": [{"status": "in_progress", "content": "Verify the links"}]}
            },
        },
    )
    for step in range(8):
        item.step(str(step))
    result = item.snapshot(item.updated + 12)
    assert result["steps"] == 8 and result["recent_actions"] == ["3", "4", "5", "6", "7"]
    assert result["last_update_seconds_ago"] == 12
    assert result["active_tools"] == ["read README.md", "use a tool"]
    assert result["reported_plan"]["in_progress"] == ["Verify the links"]
    assert "private" not in str(result)
    await emit("custom", {"type": "acp_plan_update", "update": {"sessionUpdate": "plan_removed"}})
    assert not item.plan
