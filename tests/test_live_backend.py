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
        builtin=[*BUILTIN_TOOLS, _tool("manage_checklist"), _tool("manage_recipe")],
        cli=[_tool("gh", "GitHub from the command line.\nUSAGE\n  gh <command>")],
        mcp=[_tool(name) for name in mcp],
        servers=dict.fromkeys(mcp, server),
    )


def test_tools_are_described_by_what_they_serve_and_by_server():
    lines = describe_tools(_toolset("roll_dice", "create_character"))

    assert "delegate end_conversation" in lines[0]
    assert "gh: GitHub from the command line." in lines
    assert lines[-1] == "Tabletop Games: roll dice, create character."


def test_every_builtin_has_its_words():
    """A built-in added without a line would show its name and the start of a
    description written for a model that can call it."""
    names = {
        t["name"] for t in (*BUILTIN_TOOLS, RECALL_TOOL, GENERATE_IMAGE_TOOL, DESKTOP_CONTEXT_TOOL)
    }
    app_tools = {
        "telephony_hangup",
        "manage_checklist",
        "manage_recipe",
        "get_home_status",
        "control_home_device",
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
    assert names | app_tools == live_backend._DESCRIBED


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


def test_session_and_outbound_hangup_are_independent():
    def instructions(*names):
        tools = ToolSet(builtin=[_tool(name) for name in names], cli=[], mcp=[])
        return live_backend.delegation_policy(describe_tools(tools)).render()

    both = instructions("end_conversation", "telephony_hangup")
    assert "delegate end_conversation immediately, before speaking" in both
    assert "telephony_hangup only to stop an outbound phone call" in both
    assert "end_conversation" not in instructions("telephony_hangup")
    assert "telephony_hangup" not in instructions("end_conversation")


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


async def _open(engine, live_server, *, tools=None, **settings):
    """Open a session as the engine does: the provider before the tools."""

    def media() -> _RealtimeMedia:
        lines: list[str] = []
        provider, voice, model = build_realtime_provider(
            "openai_live", {"openai_api_key": "k"}, backend_tools=lines
        )
        provider._base_url = live_server.url
        transport = MockRealtimeTransport()
        engine._register_callbacks(provider, transport)
        return _RealtimeMedia(provider, voice, model, transport, None, None, 24000, lines)

    media_used, _ = await engine._open_realtime_session(
        media(),
        media,
        "Be brief.",
        tools or _toolset(*(f"spell_{i}" for i in range(30))),
        settings={"provider": "openai_live", "conversation_memory": False, **settings},
        provider_config=None,
        skills=None,
    )
    return media_used.provider


async def _delegate(live_server, turn, transcript, name, arguments):
    send = live_server.socket.send
    await send(json.dumps({"type": "session.input_transcript.delta", "delta": transcript}))
    await send(
        json.dumps(
            {
                "type": "session.delegation.created",
                "delegation": {"id": turn, "target": "responses"},
            }
        )
    )
    await send(
        json.dumps(
            {
                "type": "response.event",
                "delegation_id": turn,
                "event": {
                    "type": "response.output_item.done",
                    "item": {
                        "type": "function_call",
                        "name": name,
                        "call_id": f"call-{turn}",
                        "arguments": json.dumps(arguments),
                    },
                },
            }
        )
    )


async def test_delegated_hangup_ends_the_assistant_session(engine, live_server):
    tools = _toolset()
    tools.builtin.append(_tool("telephony_hangup"))
    calls = []
    engine.tool_started.connect(lambda call: calls.append(call.name))
    try:
        await _open(engine, live_server, tools=tools)
        engine._set_state(EngineState.ACTIVE)
        await _delegate(live_server, "end", "Parfait. Tu peux raccrocher.", "end_conversation", {})
        await until(lambda: engine.state == EngineState.IDLE, timeout=10)
        assert engine._session is None
        assert calls == ["end_conversation"]
    finally:
        await engine.shutdown()


@pytest.mark.parametrize("tool_search", ["off", "on"])
async def test_the_session_opens_with_its_tools_described(engine, live_server, tool_search):
    """Tool Search keeps the MCP tools out of the session, not out of this."""
    await _open(engine, live_server, tool_search_mode=tool_search)
    await engine._kit.close()

    (session,) = live_server.opened
    told = session["instructions"]
    assert told.startswith("Be brief.")
    assert "delegate end_conversation immediately, before speaking" in told
    assert "clearly says goodbye" in told
    assert "- Tabletop Games: spell 0, spell 1," in told
    assert "Delegate each follow-up" in told
    assert "delegate the addition after the first result" in told
    assert "check or uncheck items by voice" in told
    assert "change steps by touch" in told and "guide cooking" in told
    assert "suggest a pancake recipe for four" in told
    assert "automatically displays the card" in told
    assert "before speaking any ingredient" in told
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
    end = next(t for t in backend["tools"] if t.get("name") == "end_conversation")
    assert "Call this tool immediately" in end["description"]
    assert "clearly says goodbye" in end["description"]
    assert "goodbye first" not in end["description"]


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


def test_recipe_display_is_advertised_only_with_both_tools():
    def lines(*names):
        tools = ToolSet(builtin=[_tool(name) for name in names], cli=[], mcp=[], servers={})
        return " ".join(describe_tools(tools))

    assert "Recipe cards" in lines("manage_recipe", "show_card")
    assert "Recipe cards" not in lines("manage_recipe")
    assert "Recipe cards" not in lines("show_card")


async def test_spoken_french_ingredients_prompt_one_review_before_interruption(
    engine, live_server, monkeypatch
):
    from roomkit_assistant.cards.recipe import live

    monkeypatch.setattr(live, "_GRACE_SECONDS", 0.05)
    provider = await _open(engine, live_server)
    engine._set_state(EngineState.ACTIVE)
    commands = []

    def control(command):
        if command.kind == "recipe":
            commands.append(command.action)
        return {"display": "missing", "visible": False}

    engine.card_control = control
    replies = []
    provider.on_response_end(lambda session: replies.append(session))

    async def delta(direction, text):
        await live_server.socket.send(
            json.dumps({"type": f"session.{direction}_transcript.delta", "delta": text})
        )

    try:
        await delta("input", "Tu peux me proposer une recette de crêpes pour quatre personnes ?")
        await delta("output", "Pour quatre personnes, comptez environ 2")
        await delta("output", "50 gram")
        await delta("output", "mes de farine, quatre oeufs, un demi-litre de lait")
        await until(lambda: bool(live_server.instructions))
        assert not replies
        (instruction,) = live_server.instructions
        assert "delegate" in instruction and "recipe card" in instruction
        assert "farine" not in instruction and "250" not in instruction
        assert commands == ["status"]
        await delta("input", "Et la carte ?")
        await delta("output", ", une pincée de sel, deux cuillères de sucre.")
        await until(lambda: len(replies) == 1)
        assert live_server.instructions == [instruction]
    finally:
        await engine._cleanup()
        await engine._kit.close()


async def _delegate(live_server, turn, transcript, name, arguments):
    send = live_server.socket.send
    await send(json.dumps({"type": "session.input_transcript.delta", "delta": transcript}))
    await send(
        json.dumps(
            {
                "type": "session.delegation.created",
                "delegation": {"id": turn, "target": "responses"},
            }
        )
    )
    await send(
        json.dumps(
            {
                "type": "response.event",
                "delegation_id": turn,
                "event": {
                    "type": "response.output_item.done",
                    "item": {
                        "type": "function_call",
                        "name": name,
                        "call_id": f"call-{turn}",
                        "arguments": json.dumps(arguments),
                    },
                },
            }
        )
    )


def test_live_describes_only_available_timer_actions():
    def instructions(*names):
        tools = ToolSet(builtin=[_tool(name) for name in names], cli=[], mcp=[])
        return live_backend.delegation_policy(describe_tools(tools)).render()

    assert "Timers" not in instructions("show_card")
    assert "Timers (list and check time left)" in instructions("timer_list")
    assert "Timers (start, cancel)" in instructions("timer_start", "timer_cancel")


async def test_live_timer_follow_ups_keep_the_same_countdown(engine, live_server, monkeypatch):
    from unittest.mock import AsyncMock

    from roomkit_assistant import desktop_tools
    from roomkit_assistant.cards.timer import service, tools

    monkeypatch.setattr(desktop_tools, "serves", lambda name: name in tools.NATIVE)
    monkeypatch.setattr(service, "time", lambda: 100.0)
    native = AsyncMock(
        side_effect=[
            ("started", {"runs_in": "host", "id": 1, "seconds": 600, "label": "pâtes"}),
            ("cancelled", {"cancelled": {"remaining_seconds": 556}}),
            ("started", {"runs_in": "host", "id": 2, "seconds": 556, "label": "pâtes"}),
        ]
    )
    monkeypatch.setattr(tools, "native", native)
    toolset = _toolset()
    toolset.builtin.extend(_tool(name) for name in sorted(tools.NATIVE))
    updates = []
    engine.timers.updated.connect(updates.append)
    try:
        await _open(engine, live_server, tools=toolset)
        engine._set_state(EngineState.ACTIVE)
        session = live_server.opened[0]
        told = session["instructions"]
        assert "delegate every timer request before speaking" in told
        assert "short follow-ups" in told
        assert tools.RESULT_GUIDANCE in told
        backend = session["delegation"]["responses"]
        names = {t.get("name") for t in backend["tools"]}
        assert names >= tools.NATIVE | tools.ACTIONS
        for tool in backend["tools"]:
            if tool.get("name") in tools.ACTIONS:
                assert tools.RESULT_GUIDANCE in tool["description"]

        await _delegate(
            live_server,
            "start",
            "Mets-moi un minuteur de dix minutes pour les pâtes.",
            "timer_start",
            {"seconds": 600, "label": "pâtes"},
        )
        await until(lambda: len(updates) == 1)
        await _delegate(live_server, "pause", "Tu peux mettre en pause ?", "timer_pause", {})
        await until(lambda: len(updates) == 2)
        await _delegate(live_server, "resume", "Tu peux le relancer ?", "timer_resume", {})
        await until(lambda: len(updates) == 3)
        assert [(t.id, t.paused, t.remaining(100)) for t in updates] == [
            (1, False, 600),
            (1, True, 556),
            (1, False, 556),
        ]
        assert native.await_args.args == ("timer_start", {"seconds": 556, "label": "pâtes"})
    finally:
        await engine.shutdown()


def test_live_only_offers_search_follow_ups_with_a_search_provider():
    def instructions(name):
        tools = ToolSet(builtin=[_tool(name)], cli=[], mcp=[])
        return live_backend.delegation_policy(describe_tools(tools)).render()

    search = instructions("web_search")
    reader = instructions("web_fetch")
    assert "delegate a new search" in search and "known URL" not in search
    assert "known URL" in reader and "delegate a new search" not in reader
    assert "delegate a new search" not in instructions("show_card")


async def test_delegated_web_search_shows_sources_without_show_card(
    engine, live_server, monkeypatch
):
    search = pytest.importorskip("roomkit_tools.search")
    calls = []
    cards = []
    engine.card_requested.connect(cards.append)
    engine.tool_started.connect(lambda call: calls.append(call.name))

    async def lookup(self, args):
        title = "Parc" if args["query"] == "Québec" else "Karaoké"
        source = {"title": title, "url": f"https://example.org/{len(calls)}"}
        payload = {"kind": "results", "results": [source]}
        return {"text": "Search response", "data": {"payload": payload}}

    monkeypatch.setattr(search.WebSearchTool, "call", lookup)
    tools = await engine._setup_tools({})
    try:
        provider = await _open(engine, live_server, tools=tools)
        speech_ended = asyncio.Event()
        provider.on_speech_end(lambda session: speech_ended.set())
        engine._set_state(EngineState.ACTIVE)
        session = live_server.opened[0]
        assert "original goal and updated constraints" in session["instructions"]
        assert "Only report progress on an active request" in session["instructions"]
        assert "confirmed running task" in session["instructions"]
        backend = session["delegation"]["responses"]
        assert "IANA time zone" in backend["instructions"]
        assert "Exclude past starts" in backend["instructions"]
        await _delegate(
            live_server, "find", "Que faire à Québec ?", "web_search", {"query": "Québec"}
        )
        await until(lambda: bool(cards))
        assert calls == ["web_search"]
        assert cards[0].id == "search" and cards[0].items[0].label == "Parc"

        # Replay a second delegation after the user rejects the first event's time.
        await until(speech_ended.is_set)
        await _delegate(
            live_server,
            "later",
            "Il est déjà 21 h 39, c’est trop tard pour ça.",
            "web_search",
            {"query": "Québec après 21 h 39"},
        )
        await until(lambda: len(cards) == 2)
        assert calls == ["web_search", "web_search"]
        assert [item.label for item in cards[1].items] == ["Karaoké"]
    finally:
        await engine.shutdown()


async def test_delegated_recipe_reaches_the_home_once(qtbot, live_server):
    pytest.importorskip("roomkit_tools.recipe")
    from roomkit_assistant.widgets.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window._header.assistant.click()
    engine = window._engine
    tools = await engine._setup_tools({})
    tools.mcp.extend(_tool(f"spell_{i}") for i in range(120))
    await _open(engine, live_server, tools=tools, tool_search_mode="on")
    engine._set_state(EngineState.ACTIVE)
    try:
        backend = live_server.opened[0]["delegation"]["responses"]
        recipe = next(t for t in backend["tools"] if t.get("name") == "manage_recipe")
        assert "create" in recipe["parameters"]["properties"]["action"]["enum"]
        assert "suggest or give a recipe" in backend["instructions"]
        send = live_server.socket.send
        await send(
            json.dumps(
                {
                    "type": "session.input_transcript.delta",
                    "delta": "Une recette de crêpes pour quatre ?",
                }
            )
        )
        await send(
            json.dumps(
                {
                    "type": "session.delegation.created",
                    "delegation": {"id": "cook", "target": "responses"},
                }
            )
        )
        args = dict(
            action="create",
            title="Crêpes",
            servings=4,
            ingredients=["250 g de farine", "4 œufs", "500 ml de lait"],
            steps=["Mélanger les ingrédients.", "Faire cuire les crêpes."],
        )
        await send(
            json.dumps(
                {
                    "type": "response.event",
                    "delegation_id": "cook",
                    "event": {
                        "type": "response.output_item.done",
                        "item": {
                            "type": "function_call",
                            "name": "manage_recipe",
                            "call_id": "c1",
                            "arguments": json.dumps(args),
                        },
                    },
                }
            )
        )
        deck = window.assistant_mode.home.carousel
        await until(lambda: "card:recipe" in deck.cards)
        card = deck.cards["card:recipe"]
        assert card.current and card.data.servings == 4 and card.data.title == args["title"]
        assert card.data.ingredients == args["ingredients"]
        await send(
            json.dumps(
                {
                    "type": "session.output_transcript.delta",
                    "delta": "250 g de farine, quatre œufs, du lait.",
                }
            )
        )
        await asyncio.sleep(0.8)
        assert not live_server.instructions
    finally:
        await engine._cleanup()
        await engine._kit.close()


@pytest.mark.parametrize(
    "case", ["interruption", "late_delegation", "dismissed", "unit_only", "off"]
)
async def test_recipe_review_does_not_override_speech_or_existing_work(case, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from roomkit_assistant.cards.recipe import live

    monkeypatch.setattr(live, "_GRACE_SECONDS", 0)
    session = object()
    inject = AsyncMock()
    engine = SimpleNamespace(
        _session=session,
        _channel=SimpleNamespace(inject_text=inject),
        _create_owned_task=asyncio.create_task,
        _cards_allowed=lambda: True,
        _private_session_tool=lambda _: case != "off",
        card_control=lambda _: {"display": "dismissed" if case == "dismissed" else "missing"},
    )
    provider = Mock()
    live.RecipeFollowUp(engine, provider)
    start = provider.on_speech_start.call_args.args[0]
    reply = provider.on_response_start.call_args.args[0]
    transcript = provider.on_transcription.call_args.args[0]
    delegated = provider.on_delegation.call_args.args[0]
    start(session)
    reply(session)
    prefix = "250 g is 0.25 kg." if case == "unit_only" else "250 g flour, milk, eggs"
    transcript(session, prefix, "assistant", False)
    if case == "interruption":
        start(session)
    if case == "late_delegation":
        delegated(session, "call", "hosted")
    transcript(session, prefix, "assistant", True)
    await asyncio.sleep(0.01)
    inject.assert_not_awaited()


@pytest.mark.parametrize("selected,control", [(False, False), (True, False), (True, True)])
async def test_live_home_permissions(engine, live_server, selected, control):
    pytest.importorskip("roomkit_tools.home")
    if control:
        pytest.importorskip("roomkit_tools.home_control")
    from roomkit_assistant.home_control import CONTROL, GRANT, grant
    from roomkit_assistant.home_sources import LIVE_CONTEXT, PROVIDER, SERVER

    server = dict(
        name="Hubitat",
        enabled=False,
        id="saved",
        transport="streamable_http",
        url="https://hub.invalid/mcp",
    )
    settings = {
        PROVIDER: "hubitat",
        SERVER: "saved" if selected else "",
        GRANT: grant(server) if control else "",
        "mcp_servers": json.dumps([server]),
    }
    tools = await engine._setup_tools(settings)
    tools.mcp.extend(_tool(f"other_{i}") for i in range(120))
    try:
        await _open(engine, live_server, tools=tools, tool_search_mode="auto")
        session = live_server.opened[0]
        names = {t.get("name") for t in session["delegation"]["responses"]["tools"]}
        assert ("get_home_status" in names) == selected
        assert ("Smart home readings" in session["instructions"]) == selected
        assert (CONTROL in names) == control
        assert ("Smart home control" in session["instructions"]) == control
        assert "hubitat_turn_on" not in names
        assert LIVE_CONTEXT not in names
        assert "hub.invalid" not in str(session)
    finally:
        await engine._cleanup()
        await engine._kit.close()


async def test_whatsapp_is_named_in_live_and_delegated_instructions(
    engine, live_server, monkeypatch
):
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    from roomkit_assistant import phone_tools

    monkeypatch.setattr(
        phone_tools, "whatsapp_device", lambda: SimpleNamespace(label="WhatsApp · ••••2222")
    )
    settings = {"phone_enabled": True, "phone_transport": "whatsapp", "phone_contacts": ""}
    phone = phone_tools.PhoneTools(engine, settings, frozenset())
    tools = ToolSet(builtin=phone.definitions(), cli=[], mcp=[])
    try:
        await _open(engine, live_server, tools=tools, tool_search_mode="on", **settings)
        (session,) = live_server.opened
        assert "outbound WhatsApp voice call" in session["instructions"]
        assert "Find a WhatsApp contact by name" in session["instructions"]
        backend = session["delegation"]["responses"]
        offered = {tool["name"]: tool for tool in backend["tools"]}
        assert "WhatsApp" in offered["telephony_call"]["description"]
        assert "Do not run a contact lookup first" in offered["telephony_call"]["description"]
        assert "standalone lookup" in backend["instructions"]
        assert "whatsapp_find_contact" in offered
        assert "telephony_send_dtmf" not in offered
        assert "2222" not in session["instructions"]
    finally:
        await phone.close()
        await engine._kit.close()


@pytest.mark.parametrize(
    "transcript,command,expected",
    [
        ("Est-ce que tu peux l’éteindre ? La lumière Salon.", {"action": "off"}, {}),
        (
            "Mets la lumière Salon en bleu.",
            {"action": "set_color", "hue": 240},
            {"on": True, "hue": 67, "saturation": 100},
        ),
        (
            "Passe la lampe Salon en blanc chaud.",
            {"action": "set_white", "kelvin": 2700},
            {"on": True, "colorTemperature": 2700},
        ),
    ],
)
async def test_live_french_light_follow_up_with_filled_optional_fields(
    engine, live_server, monkeypatch, transcript, command, expected
):
    """Replay the delegated follow-up, including a light with a room-like name."""
    pytest.importorskip("roomkit_tools.home_control")
    from roomkit_assistant import home_sources
    from roomkit_assistant.home_control import CONTROL, GRANT, grant
    from roomkit_assistant.home_sources import LIVE_CONTEXT, PROVIDER, SERVER

    method = "hubitat_light_set" if expected else "hubitat_turn_off"
    calls = []
    cards = []
    results = []
    engine.card_requested.connect(cards.append)
    engine.tool_finished.connect(results.append)

    class Manager:
        def __init__(self, configs, *, standby):
            assert standby and len(configs) == 1

        async def connect_all(self):
            pass

        def get_tool_server(self, name):
            return "Hubitat" if name in {LIVE_CONTEXT, method} else None

        async def handle_tool_call(self, name, arguments):
            calls.append((name, arguments))
            if name == method:
                return json.dumps({"result": "ok"})
            # The first observation after the command still reports the old value.
            changed = len(calls) >= 5
            lamp = {
                "id": 713,
                "displayName": "Salon",
                "roomName": None,
                "capabilities": [
                    "Light",
                    "Switch",
                    "SwitchLevel",
                    "ColorControl",
                    "ColorTemperature",
                ],
                "attributes": [
                    {"name": "switch", "value": "off" if changed and not expected else "on"},
                    {"name": "level", "value": 92},
                    {
                        "name": "colorMode",
                        "value": "CT" if changed and "kelvin" in command else "RGB",
                    },
                    {"name": "hue", "value": 67 if changed else 0},
                    {"name": "saturation", "value": 100},
                    {"name": "colorTemperature", "value": 2700 if changed else 4000, "unit": "°K"},
                ],
            }
            return json.dumps({"result": json.dumps({"devices": [lamp]})})

        async def close_all(self):
            pass

    monkeypatch.setattr(home_sources, "MCPManager", Manager)
    hub = dict(
        name="Hubitat",
        enabled=False,
        id="saved",
        transport="streamable_http",
        url="https://hub.invalid/mcp",
    )
    settings = {
        PROVIDER: "hubitat",
        SERVER: hub["id"],
        GRANT: grant(hub),
        "mcp_servers": json.dumps([hub]),
    }

    tools = await engine._setup_tools(settings)
    tools.mcp.extend(_tool(f"other_{i}") for i in range(120))
    try:
        await _open(engine, live_server, tools=tools, tool_search_mode="auto")
        engine._set_state(EngineState.ACTIVE)
        await _delegate(
            live_server,
            "read",
            "Quelles lumières sont allumées ?",
            "get_home_status",
            {"category": "light", "only_on": True},
        )
        await until(lambda: len(results) == 1)
        assert cards[0].items[0].label == "Salon"
        backend = live_server.opened[0]["delegation"]["responses"]
        tool = next(t for t in backend["tools"] if t.get("name") == CONTROL)
        assert command["action"] in tool["parameters"]["properties"]["action"]["enum"]
        args = dict(
            category="light",
            device="Salon",
            room="",
            level=0,
            all_lights=False,
            hue=0,
            saturation=100,
            kelvin=2000,
        )
        await _delegate(live_server, "change", transcript, CONTROL, {**args, **command})
        await until(lambda: len(results) == 2)
        assert results[-1].status == "completed"
        assert [name for name, _ in calls] == [
            LIVE_CONTEXT,
            LIVE_CONTEXT,
            method,
            LIVE_CONTEXT,
            LIVE_CONTEXT,
        ]
        assert calls[1] == calls[3] == calls[4]
        assert len(cards) == 2
        assert calls[1][1]["query"] == "Salon" and "room" not in calls[1][1]
        assert calls[2][1] == {"deviceId": 713, **expected}
        assert cards[-1].confirmed
        assert cards[-1].items[0].value == ("on" if expected else "off")
    finally:
        await engine._cleanup()
        await engine._kit.close()


async def test_live_delegates_a_private_text_without_enabling_calls(
    engine, live_server, monkeypatch
):
    from unittest.mock import AsyncMock

    from roomkit.models.delivery import ProviderResult

    from roomkit_assistant import phone_tools
    from roomkit_assistant.message_backends import WHATSAPP_MESSAGES
    from roomkit_assistant.message_tools import SEND
    from roomkit_assistant.phone_contacts import PhoneChoice
    from roomkit_assistant.settings import save_settings

    settings = {
        WHATSAPP_MESSAGES: True,
        "phone_contacts": "Chloé = +12025550123",
        "disabled_tools": '["whatsapp_find_contact"]',
    }
    save_settings(settings)
    send = AsyncMock(
        return_value=ProviderResult(
            success=True, provider_message_id="id", metadata={"status": "acknowledged"}
        )
    )
    device = SimpleNamespace(label="WhatsApp · ••••2222", send_text=send)
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    approve = AsyncMock(side_effect=lambda req: PhoneChoice(req.matches(req.query)[0]))
    monkeypatch.setattr(phone_tools, "confirm", approve)
    tools = await engine._setup_tools(settings)
    results = []
    engine.tool_finished.connect(results.append)
    try:
        await _open(engine, live_server, tools=tools, tool_search_mode="on", **settings)
        engine._set_state(EngineState.ACTIVE)
        opened = live_server.opened[0]
        assert "send_message" in opened["instructions"]
        assert "2222" not in opened["instructions"]
        backend = opened["delegation"]["responses"]
        offered = {tool.get("name") for tool in backend["tools"]}
        assert SEND in offered and "telephony_call" not in offered
        await _delegate(
            live_server,
            "text",
            "Écris bonjour à Chloé sur WhatsApp",
            SEND,
            {"contact": "Chloé", "message": "Bonjour", "service": "whatsapp"},
        )
        await until(lambda: bool(results))
        assert results[-1].status == "completed", results[-1].text
        approve.assert_awaited_once()
        send.assert_awaited_once()
        assert send.await_args.args == ("+12025550123", "Bonjour")
    finally:
        await engine.shutdown()
