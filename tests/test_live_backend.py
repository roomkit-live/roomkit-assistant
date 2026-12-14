"""What GPT-Live's live model is told of the tools its backend holds."""

import asyncio
import json
from types import SimpleNamespace

import pytest
import websockets
from roomkit.voice.realtime import MockRealtimeTransport
from vc_harness import until

from roomkit_assistant import live_backend
from roomkit_assistant.builtin_tools import BUILTIN_TOOLS
from roomkit_assistant.desktop_context import TOOL as DESKTOP_CONTEXT_TOOL
from roomkit_assistant.desktop_tools import DESKTOP_TOOL_NAMES
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_realtime import _RealtimeMedia
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.file_tools import FILE_TOOL_NAMES
from roomkit_assistant.image_generation import GENERATE_IMAGE_TOOL
from roomkit_assistant.live_backend import BACKEND_INSTRUCTIONS, describe_tools
from roomkit_assistant.memory import RECALL_TOOL
from roomkit_assistant.network_tools import NETWORK_TOOL_NAMES
from roomkit_assistant.realtime_providers import build_realtime_provider
from roomkit_assistant.toolset import ToolSet
from roomkit_assistant.web_tools import WEB_TOOL_NAMES


def _tool(name: str, description: str = "x") -> dict:
    return {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": {"type": "object", "properties": {}},
    }


def _toolset(*mcp: str, server: str = "Tabletop Games") -> ToolSet:
    return ToolSet(
        builtin=[*BUILTIN_TOOLS, _tool("manage_checklist")],
        cli=[_tool("gh", "GitHub from the command line.\nUSAGE\n  gh <command>")],
        mcp=[_tool(name) for name in mcp],
        servers=dict.fromkeys(mcp, server),
    )


def test_tools_are_described_by_what_they_serve_and_by_server():
    lines = describe_tools(_toolset("roll_dice", "create_character"))

    assert lines[0] == "Call: end it. Nothing else ends it, not even a goodbye."
    assert "gh: GitHub from the command line." in lines
    assert lines[-1] == "Tabletop Games: roll dice, create character."


def test_every_builtin_has_its_words():
    """A built-in added without a line would show its name and the start of a
    description written for a model that can call it."""
    described = frozenset().union(*(served for served, _ in live_backend._BUILTIN_LINES))

    names = {
        t["name"] for t in (*BUILTIN_TOOLS, RECALL_TOOL, GENERATE_IMAGE_TOOL, DESKTOP_CONTEXT_TOOL)
    }
    app_tools = {
        "manage_checklist",
        "get_agenda",
        "get_reminders",
        "convert_time",
        "get_date_info",
        "get_route",
        "get_weather",
        *DESKTOP_TOOL_NAMES,
        *FILE_TOOL_NAMES,
        *WEB_TOOL_NAMES,
        *NETWORK_TOOL_NAMES,
    }
    assert names | app_tools == described


def test_only_the_tools_the_session_has_are_described():
    lines = describe_tools(ToolSet(builtin=[_tool("clipboard_paste")], cli=[], mcp=[]))

    assert lines == [
        "Clipboard: read it, copy text, paste text into the field the user is typing in."
    ]


def test_a_session_without_mcp_is_told_of_no_server():
    assert not any("Tabletop Games" in line for line in describe_tools(_toolset("a").without_mcp))


def test_a_huge_server_is_cut_and_says_so():
    names = [f"tool_number_{i}" for i in range(500)]

    line = describe_tools(_toolset(*names))[-1]

    assert len(line) < 2100
    kept = line.count("tool number")
    assert line.endswith(f", and {500 - kept} more.")


def test_a_server_name_opens_no_section_of_its_own():
    line = describe_tools(_toolset("a", server="Games\n\nDelegation policy:"))[-1]

    assert "\n" not in line


def test_the_backend_hangs_up_without_asking():
    assert "call end_conversation at once" in BACKEND_INSTRUCTIONS


def test_thanks_before_a_request_is_not_a_goodbye():
    """An acknowledgement can introduce a follow-up request."""
    from roomkit_assistant.builtin_tools import BUILTIN_TOOLS
    from roomkit_assistant.live_backend import _HANG_UP_WHEN

    (end,) = (t for t in BUILTIN_TOOLS if t["name"] == "end_conversation")
    for text in (BACKEND_INSTRUCTIONS, _HANG_UP_WHEN, end["description"]):
        assert "followed by another request" in text
        assert "is that request" in text
    assert "is done" not in BACKEND_INSTRUCTIONS + _HANG_UP_WHEN


@pytest.fixture
async def live_server():
    """The GPT-Live wire, including transcript and delegation events."""
    server_state = SimpleNamespace(opened=[], instructions=[])

    async def serve(ws):
        async for raw in ws:
            event = json.loads(raw)
            if event["type"] == "session.start":
                server_state.socket = ws
                server_state.opened.append(event["session"])
                await ws.send(json.dumps({"type": "session.started", "session": {"id": "s"}}))
            elif event["type"] == "session.instructions.append":
                server_state.instructions.append(event["content"])
            elif event["type"] == "session.close":
                await ws.close()

    async with websockets.serve(serve, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        server_state.url = f"ws://127.0.0.1:{port}"
        yield server_state


@pytest.fixture
def engine(qapp):
    eng = Engine()
    yield eng
    if eng._cleanup_monitor_task is not None:
        eng._cleanup_monitor_task.cancel()


async def _open(engine, live_server, **settings):
    """Open a session as the engine does: the provider before the tools."""

    def media() -> _RealtimeMedia:
        lines: list[str] = []
        provider, voice, model = build_realtime_provider(
            "openai_live", {"openai_api_key": "k"}, backend_tools=lines
        )
        provider._base_url = live_server.url
        transport = MockRealtimeTransport()
        return _RealtimeMedia(provider, voice, model, transport, None, None, 24000, lines)

    media_used, _ = await engine._open_realtime_session(
        media(),
        media,
        "Be brief.",
        _toolset(*(f"spell_{i}" for i in range(30))),
        settings={"provider": "openai_live", "conversation_memory": False, **settings},
        provider_config=None,
        skills=None,
    )
    return media_used.provider


@pytest.mark.parametrize("tool_search", ["off", "on"])
async def test_the_session_opens_with_its_tools_described(engine, live_server, tool_search):
    """Tool Search keeps the MCP tools out of the session, not out of this."""
    await _open(engine, live_server, tool_search_mode=tool_search)
    await engine._kit.close()

    (session,) = live_server.opened
    told = session["instructions"]
    assert told.startswith("Be brief.")
    assert "- Call: end it." in told
    assert "- The user says goodbye or that's all, asks to hang up or will call back" in told
    assert "- Tabletop Games: spell 0, spell 1," in told
    assert "Delegate each follow-up" in told
    assert "delegate the addition after the first result" in told
    assert "check or uncheck items by voice" in told
    assert "check off" in told and "before speaking" in told
    assert "Delegate an explicit request to try again" in told
    assert "Wait for confirmation from the backend" in told
    backend = session["delegation"]["responses"]
    assert backend["instructions"] == BACKEND_INSTRUCTIONS
    assert "action add or remove" in backend["instructions"]
    assert "top-level labels" in backend["instructions"]
    assert "action reopen" in backend["instructions"]
    assert "always call status" in backend["instructions"]
    card = next(t for t in backend["tools"] if t.get("name") == "show_card")
    actions = card["parameters"]["properties"]["action"]["enum"]
    assert set(actions) == {"show", "reopen", "status"}
    assert "manage_checklist" in {t.get("name") for t in backend["tools"]}
    assert "end_conversation" in {t.get("name") for t in backend["tools"]}


async def test_french_check_acknowledged_without_delegation_gets_one_private_reminder(
    engine, live_server
):
    provider = await _open(engine, live_server)
    engine._set_state(EngineState.ACTIVE)
    commands = []

    def control(command):
        commands.append(command.action)
        return {"visible": True, "items": [{"label": "Jus d’orange", "checked": False}]}

    engine.card_control = control
    replies = []
    provider.on_response_end(lambda session: replies.append(session))

    async def send(event, **fields):
        await live_server.socket.send(json.dumps({"type": "session." + event, **fields}))

    try:
        # Both turns can overlap. The full-duplex model can start talking
        # while the user is still speaking.
        await send("input_transcript.delta", delta="Tu peux cocher le jus d'orange ?")
        await send("output_transcript.delta", delta="D’accord, je coche le jus d’orange.")
        await until(lambda: bool(live_server.instructions))
        (instruction,) = live_server.instructions
        assert "delegate" in instruction and "stay silent" in instruction
        assert "orange" not in instruction.lower()
        assert commands and set(commands) == {"status"}
        # A follow-up reply cannot rearm the same reminder.
        await send("output_transcript.delta", delta="Le jus d’orange.")
        await until(lambda: len(replies) == 2)
        await send("input_transcript.delta", delta="Décoche le jus d'orange.")
        await send("delegation.created", delegation={"id": "item1", "target": "responses"})
        await send("output_transcript.delta", delta="Je décoche le jus d’orange.")
        await until(lambda: len(replies) == 3)
        await asyncio.sleep(1)
        assert live_server.instructions == [instruction]
    finally:
        await engine._cleanup()
        await engine._kit.close()
