"""Scripted models, real phone tools and loopback-only SIP endpoints."""

import asyncio
import errno
import json
import secrets
import socket
from unittest.mock import AsyncMock, Mock

import pytest
from roomkit.providers.ai import AIResponse, AIToolCall, MockAIProvider
from roomkit.voice.realtime import MockRealtimeProvider, MockRealtimeTransport
from roomkit.voice.stt.mock import MockSTTProvider
from roomkit.voice.tts.mock import MockTTSProvider

from roomkit_assistant import phone_tools, phone_voice
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_realtime import _RealtimeMedia
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.phone_contacts import Contact, PhoneChoice, PhoneRequest, saved_contacts
from roomkit_assistant.settings import save_settings
from roomkit_assistant.toolset import SESSION_TOOLS, reachable_mcp_tools

LOCAL = "127.0.0.1"
REPLY = "Vendredi à 15 h."


def approve_first(request):
    return PhoneChoice(request.matches(request.query)[0])


def test_directory_and_isolation():
    def matches(directory):
        request = PhoneRequest(
            "dial", "SIP", "marie", sources=(saved_contacts(directory),), routes=("sip",)
        )
        return [contact.number for contact in request.matches("marie")]

    assert matches("Marie = 101") == ["101"]
    assert matches("Marie=123\nMarie=456\nMarie=123") == ["123", "456"]
    for value in ("", "Marie = sip:123@evil", "Marie=12;345"):
        assert matches(value) == []
    assert set(phone_tools.PHONE_TOOLS) <= SESSION_TOOLS
    assert not reachable_mcp_tools([], [], [{"name": n} for n in phone_tools.PHONE_TOOLS])[0]


@pytest.fixture
async def engine(qapp, monkeypatch):
    engine = Engine()
    monkeypatch.setattr(engine, "_finalize_event_loop", AsyncMock())
    monkeypatch.setattr(
        "roomkit_assistant.session_tools.SessionTools.install_files_and_web",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr("roomkit_assistant.engine.desktop_tools", lambda: [])
    yield engine
    await engine.shutdown()


def ports():
    # The peer binds RTCP on RTP + 1. Keep both out of the caller's RTP range
    # (10000–19999) and the ephemeral ports used for SIP on the CI hosts.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sip:
        sip.bind((LOCAL, 0))
        for _ in range(32):
            port = 20000 + 2 * secrets.randbelow(5000)
            with (
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as rtp,
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as rtcp,
            ):
                try:
                    rtp.bind((LOCAL, port))
                    rtcp.bind((LOCAL, port + 1))
                except OSError as exc:
                    if exc.errno != errno.EADDRINUSE:
                        raise
                    continue
                return sip.getsockname()[1], port
    pytest.fail("No available loopback RTP/RTCP port pair")


async def wait_for(check):
    async with asyncio.timeout(6):
        while not check():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize(
    "mode,live,ending",
    [
        ("realtime", False, "quote"),
        ("voice_channel", False, "quote"),
        ("realtime", True, "agent"),
        ("voice_channel", True, "quote"),
        ("realtime", False, "disconnected"),
        ("voice_channel", False, "disconnected"),
        ("realtime", False, "duration_limit"),
    ],
)
async def test_phone_call_returns_to_original_session(engine, mode, live, ending, monkeypatch):
    pytest.importorskip("aiosipua")
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    from roomkit.core.exceptions import ToolRefusedError
    from roomkit.tools.context import ToolCallContext, tool_turn_context
    from roomkit.voice.backends import SIPVoiceBackend

    from roomkit_assistant.cards.phone.model import PhoneCard

    cards = []
    engine.card_requested.connect(
        lambda card: cards.append(card) if isinstance(card, PhoneCard) else None
    )
    callee, second = ports()
    password = secrets.token_hex(16) if live else ""
    # The peer accepts exactly one payload, so a wrong offer cannot connect.
    codec = "G722" if live else ("PCMA" if mode == "voice_channel" else "PCMU")
    if codec == "G722":
        pytest.importorskip("G722")
    identity = "sip:+15145550123@identity.example:5070" if live else ""
    peer = SIPVoiceBackend(
        local_sip_addr=(LOCAL, callee),
        auth_users={"home": password} if password else None,
        supported_codecs=[{"PCMU": 0, "PCMA": 8, "G722": 9}[codec]],
        local_rtp_ip=LOCAL,
        rtp_port_start=second,
        rtp_port_end=second + 2,
    )
    connected = asyncio.get_running_loop().create_future()
    peer.on_call(connected.set_result)
    goodbye = []
    peer.on_audio_received(lambda _, frame: goodbye.append(frame.data))
    keys = []
    peer.on_dtmf_received(lambda _, event: keys.append(event.digit))
    hung_up = asyncio.Event()
    peer.on_call_disconnected(lambda _: hung_up.set())
    if ending == "duration_limit":
        # Accelerate the watchdog without replacing the backend timeout.
        monkeypatch.setattr(phone_tools, "MIN_PHONE_DURATION", 2)
    settings = dict(
        phone_max_duration="2" if ending == "duration_limit" else "90",
        phone_instructions="Présente-toi comme l’assistant vocal de Sylvain.",
        tool_search_mode="off",
        conversation_memory=False,
        phone_enabled=True,
        phone_host=LOCAL,
        phone_password=password,
        phone_auto_from_uri=not live,
        phone_from_uri=identity,
        phone_port=str(callee),
        phone_user="home",
        phone_contacts="Marie=101\nDesk=102",
        provider="openai",
        openai_voice="echo",
        vc_llm_provider="anthropic",
        vc_tts_provider="local",
        vc_stt_provider="local",
        conversation_mode=mode,
        system_prompt="PRIVATE DESKTOP PROMPT",
    )
    if not live:
        settings["phone_codec"] = codec  # Voice cases exercise the default G722.
    use_profile = not live and mode == "realtime" and ending == "quote"
    if use_profile:
        settings["provider"] = "gemini"
        settings["phone_profiles"] = json.dumps(
            [
                {
                    "name": "Agenda",
                    "provider": "openai",
                    "model": "gpt-realtime-2.1",
                    "voice": "echo",
                    "instructions": "Agent de rendez-vous.",
                }
            ]
        )
    save_settings(settings)
    request = AIToolCall(
        id="start",
        name="telephony_call",
        arguments={"contact": "Marie", "goal": "Ask when she is free"},
    )
    model = MockAIProvider(
        streaming=True,
        ai_responses=[
            AIResponse(content="", tool_calls=[request]),
            AIResponse(content="Calling."),
            AIResponse(content="Friday at three."),
        ],
    )
    approval = AsyncMock(side_effect=approve_first)
    if use_profile:
        approval.side_effect = lambda request: PhoneChoice(
            request.matches(request.query)[0], request.profiles[1]
        )
    monkeypatch.setattr(phone_tools, "confirm", approval)
    monkeypatch.setattr("roomkit_assistant.text_chat.is_available", lambda _: True)
    monkeypatch.setattr("roomkit_assistant.engine_text.create_ai_provider", lambda *a, **k: model)
    provider = MockRealtimeProvider()
    builder = Mock(return_value=(provider, "echo", "test"))
    monkeypatch.setattr(phone_voice, "build_realtime_provider", builder)
    stt = MockSTTProvider([REPLY])
    tts = MockTTSProvider()
    llm = MockAIProvider(
        ai_responses=[
            AIResponse(content="When are you free?"),
            AIResponse(
                content="",
                tool_calls=[
                    AIToolCall(id="done", name="finish_phone_call", arguments={"answer": REPLY})
                ]
                if ending == "quote"
                else [],
            ),
            AIResponse(content="Thanks."),
        ]
    )
    monkeypatch.setattr(phone_voice, "create_ai_provider", Mock(return_value=llm))
    monkeypatch.setattr(engine, "_build_stt", AsyncMock(return_value=(stt, "local")))
    monkeypatch.setattr(engine, "_build_tts", AsyncMock(return_value=(tts, 16000)))
    from roomkit.voice.pipeline.vad import VADEvent, VADEventType
    from roomkit.voice.pipeline.vad.mock import MockVADProvider

    vad = MockVADProvider(
        [
            VADEvent(type=VADEventType.SPEECH_START),
            None,
            None,
            VADEvent(type=VADEventType.SPEECH_END, audio_bytes=b"\x00\x20" * 8000),
        ]
    )
    monkeypatch.setattr(engine, "_build_vc_vad", lambda *_: vad)
    results = []
    engine.tool_finished.connect(results.append)
    replies = []
    engine.text_followup.connect(lambda room, text: replies.append((room, text)))
    await peer.start()
    try:
        if live and mode == "voice_channel":
            from roomkit import InboundMessage, TextContent, VoiceChannel
            from roomkit.voice.backends import MockVoiceBackend
            from vc_harness import StreamingInputTTS

            engine._session_settings = settings
            ai, _, _ = await engine._build_vc_ai_channel(
                settings, model, "anthropic", engine._compose_session_prompt(settings)
            )
            engine._ai_channel = ai
            speaker = StreamingInputTTS()
            voice = VoiceChannel("voice", backend=MockVoiceBackend(), tts=speaker)
            await engine._open_vc_room(settings, voice, ai, None, "anthropic")
            await engine._kit.join(engine._room_id, "voice", participant_id="user")
            await engine._kit.process_inbound(
                InboundMessage(
                    channel_id="voice", sender_id="user", content=TextContent(body="Ask Marie")
                ),
                room_id=engine._room_id,
            )
            await wait_for(lambda: approval.await_count)
        elif live:
            primary = MockRealtimeProvider()
            media = _RealtimeMedia(
                primary, "test", "test", MockRealtimeTransport(), None, None, 24000
            )
            monkeypatch.setattr(engine, "_build_realtime_media", lambda *args: media)
            monkeypatch.setattr("roomkit_assistant.call_mode.find_call", lambda _: [])
            await engine.start(settings)
            await primary.simulate_tool_call(
                engine._session, "start", request.name, request.arguments
            )
            await wait_for(lambda: primary.tool_results)
            await primary.simulate_response_start(engine._session)
            await primary.simulate_response_end(engine._session)
        else:
            await engine.start(
                {**settings, "conversation_mode": "voice_channel", "anthropic_api_key": "test"},
                text="Ask Marie",
            )
        assert not results  # Accepting the request leaves the activity pending.
        phone = engine._clients.phone
        approval.assert_awaited_once()
        remote = await asyncio.wait_for(connected, 4)
        assert remote.metadata["caller"] == (identity or f"sip:home@{LOCAL}")
        assert remote.metadata["codec_sample_rate"] == (16000 if codec == "G722" else 8000)
        if mode == "realtime":
            await wait_for(lambda: provider.injected_texts)
            agent = next(iter(provider._sessions.values()))
            assert agent.metadata["transport_sample_rate"] == remote.metadata["codec_sample_rate"]
            config = next(c.args for c in provider.calls if c.method == "connect")
            assert builder.call_args.args[0] == "openai"
            assert "PRIVATE DESKTOP PROMPT" not in config["system_prompt"]
            if use_profile:
                assert "Agent de rendez-vous." in config["system_prompt"]
                assert settings["phone_instructions"] not in config["system_prompt"]
                assert builder.call_args.args[1]["openai_voice"] == "echo"
                assert builder.call_args.args[1]["openai_model"] == "gpt-realtime-2.1"
                assert settings["provider"] == "gemini"
            else:
                assert settings["phone_instructions"] in config["system_prompt"]
            assert "telephony_hangup" in builder.call_args.kwargs["backend_instructions"]
            assert any(
                "telephony_hangup" in line for line in builder.call_args.kwargs["backend_tools"]
            )
            assert {t["name"] for t in config["tools"]} <= {
                "finish_phone_call",
                "telephony_hangup",
                "telephony_send_dtmf",
                "telephony_blind_transfer",
            }
            await provider.simulate_tool_call(
                agent, "menu", "telephony_send_dtmf", {"digits": "00*#"}
            )
            await wait_for(lambda: len(keys) == 4)
            assert keys == list("00*#")
            if live and "telephony_blind_transfer" in phone.tools:
                # A second destination needs its own approval. Refusing it keeps
                # the original line alive so the agent can finish its mission.
                approval.side_effect = None
                approval.return_value = None
                await provider.simulate_tool_call(
                    agent, "handoff", "telephony_blind_transfer", {"contact": "Desk"}
                )
                await wait_for(lambda: approval.await_count == 2)
                (transfer,) = approval.await_args.args
                assert transfer.action == "transfer" and transfer.goal == request.arguments["goal"]
                assert transfer.service == f"SIP · {LOCAL}:{callee}"
                assert transfer.matches(transfer.query)[0].number == "102"
                assert not hung_up.is_set()
            await provider.simulate_transcription(agent, "Allô", role="user")
            await provider.simulate_transcription(
                agent, "Private agent draft", role="assistant", is_final=False
            )
            await provider.simulate_transcription(agent, "When are you free?", role="assistant")
            await provider.simulate_transcription(agent, "unfinished", role="user", is_final=False)
            await provider.simulate_transcription(agent, REPLY, role="user")
            if ending == "quote":
                await provider.simulate_tool_call(
                    agent,
                    "finish",
                    "finish_phone_call",
                    {"answer": REPLY, "availability": [REPLY]},
                )
            elif ending == "agent":
                await provider.simulate_tool_call(agent, "stop", "telephony_hangup", {})
                await wait_for(lambda: any(t[1] == "stop" for t in provider.tool_results))
                # The model finishes before the last 400 ms have gone over RTP.
                await provider.simulate_response_start(agent)
                await provider.simulate_audio(agent, b"\x00\x20" * 9600)
                await provider.simulate_response_end(agent)
            elif ending == "disconnected":
                await provider.simulate_transcription(agent, "Merci", role="user")
                await provider.simulate_transcription(agent, "Bye", role="assistant")
                await peer.disconnect(remote)
        else:
            builder.assert_not_called()
            await wait_for(lambda: tts.calls)
            assert engine._build_stt.call_args.kwargs["fresh"]
            assert engine._build_tts.call_args.kwargs["fresh"]
            assert "PRIVATE DESKTOP PROMPT" not in str(llm.calls[0])
            assert settings["phone_instructions"] in str(llm.calls[0])
            assert phone_voice.create_ai_provider.call_args.args[0] == "anthropic"
            # Deliver one scripted utterance to the call's real STT stage.
            await peer.send_audio(remote, b"\x00\x20" * 2400)
            peer.end_of_response(remote)
            await wait_for(lambda: stt.calls)
            if ending == "disconnected":
                await wait_for(lambda: len(llm.calls) >= 2)
                await peer.disconnect(remote)
        if ending != "disconnected":
            await asyncio.wait_for(hung_up.wait(), 5)
        if ending == "agent":
            assert len(goodbye) == 20
        if live and mode == "voice_channel":
            await wait_for(lambda: "Friday at three." in " ".join(speaker.spoken))
            assert REPLY in str(model.calls[-1].messages)
            assert not replies
        elif live:
            await wait_for(lambda: REPLY in str(primary.injected_texts))
            assert not replies
        else:
            await wait_for(lambda: replies)
            assert replies == [(engine._room_id, "Friday at three.")]
            assert REPLY in str(model.calls[-1].messages)
        report = (
            str(primary.injected_texts)
            if live and mode == "realtime"
            else str(model.calls[-1].messages)
        )
        assert "When are you free?" in report
        assert "Private agent draft" not in report and "unfinished" not in report
        assert "no_reply" not in report
        if ending != "quote":
            assert "recipient_transcript" in report and ending in report
        assert phone.backend._active is None
        assert results and results[0].status == "completed", results
        assert json.loads(results[0].text)["service"] == "sip"
        stored = next(iter(phone.backend._calls.values()))

        async def get_report(actor):
            ctx = ToolCallContext(room_id=phone.room, channel_id=actor, tool_call_id="status")
            with tool_turn_context(room_id=phone.room, call=ctx):
                return json.loads(
                    await phone.call("telephony_get_call_status", {"call_id": stored.id})
                )

        with pytest.raises(ToolRefusedError, match="Unknown call"):
            await get_report("other-agent")
        summary = await get_report(stored.owner.caller_id)
        assert not phone.endings
        assert summary["connected"] is True
        assert summary["duration_seconds"] >= 0
        assert [card.status for card in cards] == ["accepted", "answered", "completed"]
        assert all(card.contact == "Marie" and card.service == "SIP" for card in cards)
        assert cards[-1].duration == summary["duration_seconds"]
        assert cards[-1].reply == summary["reply"]
        assert summary["profile"] == ("Agenda" if use_profile else "Conversation")
        assert summary["recipient_turns"] >= 1
        dialogue = summary["transcript"]
        if mode == "realtime":
            expected = [
                {"speaker": "recipient", "text": "Allô"},
                {"speaker": "phone_agent", "text": "When are you free?"},
                {"speaker": "recipient", "text": REPLY},
            ]
            if ending == "disconnected":
                expected.extend(
                    [
                        {"speaker": "recipient", "text": "Merci"},
                        {"speaker": "phone_agent", "text": "Bye"},
                    ]
                )
            assert dialogue == expected
        else:
            assert dialogue[:2] == [
                {"speaker": "phone_agent", "text": "When are you free?"},
                {"speaker": "recipient", "text": REPLY},
            ]
        assert summary["goal"] == request.arguments["goal"]
        if mode == "realtime" and ending == "quote":
            assert summary["availability"] == [REPLY]
        assert summary["callback_request"] is None
        assert stored.status == "completed" and REPLY in stored.reply
        if ending == "quote":
            assert stored.reply == REPLY
        if password:
            assert password not in str(results) + str(model.calls) + str(provider.calls) + str(
                llm.calls
            )
    finally:
        if live and mode == "voice_channel":
            await engine._cleanup()
        else:
            await engine.stop()
        await peer.close()


async def test_dismissal_cancels_confirmation(qapp):
    from PySide6.QtWidgets import QDialogButtonBox

    request = PhoneRequest(
        "dial", "SIP", "Marie", "Ask when she is free", fixed=Contact("Marie", "101")
    )
    decision = asyncio.create_task(phone_tools.confirm(request))
    await asyncio.sleep(0)
    box = qapp.activeModalWidget()
    buttons = box.findChild(QDialogButtonBox)
    assert buttons.button(QDialogButtonBox.StandardButton.Cancel).isDefault()
    box.reject()
    assert not await asyncio.wait_for(decision, 1)


@pytest.mark.parametrize("revoke", [True, False])
async def test_declined_or_revoked_call_never_opens_a_line(engine, monkeypatch, revoke):
    pytest.importorskip("aiosipua")
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    from roomkit_tools import AccessRefusedError, TelephonyScope

    async def approve(request):
        if revoke:
            save_settings({"phone_enabled": False})
            return approve_first(request)
        return None

    settings = dict(
        phone_enabled=True,
        phone_host=LOCAL,
        phone_port="5060",
        phone_codec="PCMU",
        phone_user="home",
        phone_contacts="Marie=101",
    )
    save_settings(settings)
    monkeypatch.setattr(phone_tools, "confirm", approve)
    engine._clients.phone = phone = phone_tools.PhoneTools(engine, settings, frozenset())
    scope = TelephonyScope(engine._room_id, "ai", "request")
    line = AsyncMock()
    monkeypatch.setattr(phone.backend, "_line", line)
    with pytest.raises(AccessRefusedError, match="declined"):
        await phone.backend.dial(
            scope, contact="Marie", phone_number=None, goal="Ask when she is free"
        )
    line.assert_not_called()
    assert phone.backend._active is None
    assert not phone.endings


async def test_line_setup_failure_reports_approved_mission(engine, monkeypatch):
    pytest.importorskip("aiosipua")
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    from roomkit_tools import TelephonyScope

    settings = dict(
        phone_enabled=True,
        phone_host=LOCAL,
        phone_port="5060",
        phone_codec="PCMU",
        phone_user="home",
        phone_contacts="Marie=101",
        phone_profiles='[{"name":"Agenda"}]',
        phone_profile="Agenda",
    )
    save_settings(settings)
    monkeypatch.setattr(phone_tools, "confirm", AsyncMock(side_effect=approve_first))
    engine._clients.phone = phone = phone_tools.PhoneTools(engine, settings, frozenset())
    monkeypatch.setattr(phone.backend, "_line", AsyncMock(side_effect=OSError("No route")))
    engine._session_kit = Mock()
    engine._session_kit.kit.deliver = AsyncMock(return_value=Mock(status="sent"))
    scope = TelephonyScope(engine._room_id, "ai", "request")
    try:
        receipt = await phone.backend.dial(
            scope, contact="Marie", phone_number=None, goal="Ask when she is free"
        )
        await wait_for(lambda: receipt["call_id"] in phone._results)
        report = json.loads(phone._results[receipt["call_id"]])
        assert report["status"] == "failed" and report["ended_by"] == "error"
        assert report["goal"] == "Ask when she is free" and report["profile"] == "Agenda"
        assert report["reply"] is None and not phone.endings
    finally:
        engine._session_kit = None
        await phone.close()


async def test_phone_agent_requires_recipient_words_and_cannot_use_desktop():
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    from roomkit.core.exceptions import ToolRefusedError
    from roomkit_tools import TelephonyScope

    phone = Mock(tools={}, endings={})
    mission = phone_voice._Mission(phone, TelephonyScope("room", "ai", "req"), "call")
    mission.record("Bonjour.")
    with pytest.raises(ToolRefusedError):
        await mission.serve("read_file", {"path": "anything"})
    with pytest.raises(ToolRefusedError):
        await mission.serve("telephony_hangup", {"call_id": "another"})
    assert not mission.done.done()
    await mission.serve("finish_phone_call", {"answer": "Friday at three"})
    assert mission.done.done()
    assert mission.outcome("agent") == "Bonjour."
    assert phone.endings[mission.scope]["reply_source"] == "recipient_transcript"


def test_sip_identity_is_a_bare_address():
    assert (
        phone_tools.suggested_from_uri(" alice ", " trunk.example ") == "sip:alice@trunk.example"
    )
    assert (
        phone_tools.suggested_from_uri("alice@line.example", "proxy.example")
        == "sip:alice@line.example"
    )
    assert phone_tools.valid_from_uri("sip:+15145550123@line.example:5070")
    for malformed in (
        "",
        "sip:alice",
        "sip:alice:secret@example.org",
        "sip:me@example.org:65536",
        "sip:a@bad..host",
        "sip:a@host\r\nX-Test: value",
        "sip:x@host;tag=bad",
        "sip:x@host?to=bad",
    ):
        assert not phone_tools.valid_from_uri(malformed)


async def test_bad_line_settings_never_start_sip(engine, monkeypatch):
    pytest.importorskip("aiosipua")
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    settings = dict(
        phone_enabled=True,
        phone_host=LOCAL,
        phone_user="home",
        phone_port="5060",
        phone_contacts="",
    )
    monkeypatch.setattr("aiortp.codecs.get_codec", Mock(side_effect=ImportError))
    with pytest.raises(phone_tools.PhoneSetupError, match="G722"):
        phone_tools.PhoneTools(engine, settings, frozenset())
    for invalid in (
        {"phone_codec": "unknown"},
        {"phone_auto_from_uri": False, "phone_from_uri": ""},
    ):
        with pytest.raises(phone_tools.PhoneSetupError, match="Advanced settings"):
            phone_tools.PhoneTools(engine, {**settings, **invalid}, frozenset())


@pytest.mark.parametrize(
    "result",
    [
        "answered",
        "instant",
        "late_audio",
        "disabled",
        "busy",
        "cancelled",
        "provider_failed",
        "spoken_goodbye",
        "spoken_goodbye_no_prep",
    ],
)
async def test_live_protocol_during_ring_and_hangup(engine, monkeypatch, caplog, result):
    """Real GPT-Live adapter, local WebSocket and SIP peers, no model service."""
    import base64

    import websockets

    pytest.importorskip("aiosipua")
    pytest.importorskip("G722")
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    from roomkit.voice.backends import SIPVoiceBackend
    from roomkit.voice.utils import pcm16_has_activity
    from roomkit_tools import TelephonyScope

    opened = asyncio.get_running_loop().create_future()
    speech = asyncio.Event()
    ready = asyncio.Event()
    ringing = asyncio.Event()
    answer = asyncio.Event()
    first_word = asyncio.Event()
    events = []
    caplog.set_level("INFO")

    async def output(ws, pcm):
        await ws.send(
            json.dumps(
                {
                    "type": "session.output_audio.delta",
                    "delta": base64.b64encode(pcm).decode(),
                }
            )
        )

    async def serve(ws):
        async for raw in ws:
            event = json.loads(raw)
            events.append(event["type"])
            if event["type"] == "session.start":
                opened.set_result((ws, event["session"]))
                await ringing.wait()
                if result == "provider_failed":
                    await ws.close()
                    return
                if result == "instant":
                    await first_word.wait()
                await ws.send(json.dumps({"type": "session.started", "session": {"id": "test"}}))
            if event["type"] == "session.close":
                await ws.send(json.dumps({"type": "session.closed", "reason": "close_requested"}))
                return

    callee, rtp = ports()
    peer = SIPVoiceBackend(
        local_sip_addr=(LOCAL, callee),
        local_rtp_ip=LOCAL,
        rtp_port_start=rtp,
        rtp_port_end=rtp + 2,
    )
    connected = asyncio.get_running_loop().create_future()
    peer.on_call(connected.set_result)
    received = []
    hung_up = asyncio.Event()
    peer.on_call_disconnected(lambda _: hung_up.set())
    peer.on_audio_received(lambda _, frame: received.append(frame.data))

    async def delay_answer(call):
        ringing.set()
        await answer.wait()
        return (486, "Busy Here") if result == "busy" else None

    peer.set_invite_filter(delay_answer)
    settings = dict(
        provider="openai_live",
        openai_api_key="test-only",
        conversation_mode="realtime",
        phone_enabled=True,
        phone_host=LOCAL,
        phone_port=str(callee),
        phone_user="home",
        phone_contacts="Marie=101",
        phone_instructions="Présente-toi comme l’assistant vocal de Sylvain.",
        phone_prepare_greeting=result not in ("disabled", "spoken_goodbye_no_prep"),
    )
    save_settings({"phone_enabled": True})
    engine._session_settings = settings
    monkeypatch.setattr(phone_tools, "confirm", AsyncMock(side_effect=approve_first))
    original = phone_voice.build_realtime_provider
    report = asyncio.get_running_loop().create_future()

    async def receive_report(self, scope, info):
        report.set_result(info)

    monkeypatch.setattr(phone_tools.PhoneTools, "report", receive_report)
    async with websockets.serve(serve, LOCAL, 0) as server:

        def build(*args, **kwargs):
            provider, voice, model = original(*args, **kwargs)
            provider._base_url = f"ws://{LOCAL}:{server.sockets[0].getsockname()[1]}"
            connect = provider.connect

            async def prepare(*args, **kwargs):
                await connect(*args, **kwargs)
                ready.set()

            provider.connect = prepare
            provider.on_transcription(
                lambda session, text, role, final: (
                    speech.set() if role == "user" and text.strip() == REPLY else None
                )
            )
            return provider, voice, model

        monkeypatch.setattr(phone_voice, "build_realtime_provider", build)
        engine._clients.phone = phone = phone_tools.PhoneTools(engine, settings, frozenset())
        await peer.start()
        try:
            async with asyncio.timeout(10):
                scope = TelephonyScope(engine._room_id, "ai", "req")
                receipt = await phone.backend.dial(
                    scope, contact="Marie", phone_number=None, goal="Ask about Friday"
                )
                ws, session = await opened
                await ringing.wait()
                if result == "provider_failed":
                    assert (await report)["status"] == "failed"
                    assert not connected.done()
                    return
                assert not connected.done()
                assert events[0] == "session.start"
                if result == "instant":
                    answer.set()
                    remote = await connected
                    await wait_for(
                        lambda: "SIP realtime transport: accepted session" in caplog.text
                    )
                    await peer.send_audio(remote, b"\x00\x20" * 3200)
                    peer.end_of_response(remote)
                    await peer.wait_playback(remote)
                    assert events == ["session.start"]
                    first_word.set()
                else:
                    await ready.wait()
                    # An always-on provider may stream silence before pickup.
                    await output(ws, bytes(4800))
                    if settings["phone_prepare_greeting"]:
                        await wait_for(lambda: "session.instructions.append" in events)
                        if result not in ("late_audio", "spoken_goodbye"):
                            await output(ws, b"\x00\x20" * 7200)
                            await wait_for(lambda: "response_start" in caplog.text)
                            if result == "answered":
                                await wait_for(lambda: "response_end" in caplog.text)
                                # More idle frames than the startup journal can hold.
                                for _ in range(550):
                                    await output(ws, bytes(960))
                    else:
                        assert events == ["session.start"]
                    await (await ws.ping())
                    assert not received and "session.input_audio.append" not in events
                    if result == "cancelled":
                        await phone.backend.hangup(
                            TelephonyScope(engine._room_id, "ai", "stop"),
                            call_id=receipt["call_id"],
                        )
                    else:
                        answer.set()
                if result in ("busy", "cancelled"):
                    assert (await report)["status"] == result
                    await ws.wait_closed()
                    assert events == [
                        "session.start",
                        "session.instructions.append",
                        "session.close",
                    ]
                    assert not connected.done()
                    return
                remote = await connected
                await wait_for(lambda: "session.instructions.append" in events)
                await wait_for(lambda: "Phone GPT-Live ready:" in caplog.text)
                assert events.count("session.instructions.append") == 1
                assert "session.commentary.append" not in events
                assert f"preconnected={result != 'instant'}" in caplog.text
                backend = session["delegation"]["responses"]
                assert "telephony_hangup" in session["instructions"]
                assert "delegate ending this call" in session["instructions"]
                assert "With Lists available" not in session["instructions"]
                assert settings["phone_instructions"] in session["instructions"]
                assert "telephony_hangup" in backend["instructions"]
                assert "end_conversation" not in backend["instructions"]
                assert {t.get("name") for t in backend["tools"]} == {
                    "telephony_hangup",
                    "finish_phone_call",
                    "telephony_send_dtmf",
                    "telephony_blind_transfer",
                }
                if result != "answered":
                    await output(ws, b"\x00\x20" * 7200)
                await wait_for(lambda: len(received) >= 5)
                assert f"greeting_buffered={result == 'answered'}" in caplog.text
                assert events.count("session.instructions.append") == 1
                assert "answer_to_audio_ms=" in caplog.text
                assert pcm16_has_activity(received[0])
                if result != "instant":
                    await peer.send_audio(remote, b"\x00\x20" * 3200)
                await wait_for(lambda: "session.input_audio.append" in events)
                await ws.send(
                    json.dumps({"type": "session.input_transcript.delta", "delta": REPLY})
                )
                await speech.wait()
                if result.startswith("spoken_goodbye"):
                    # The live model signed off aloud and never delegated a tool call.
                    await output(ws, b"\x00\x20" * 7200)
                    for fragment in ("Merci,", " au", " revoir."):
                        await ws.send(
                            json.dumps(
                                {"type": "session.output_transcript.delta", "delta": fragment}
                            )
                        )
                    async with asyncio.timeout(4):
                        await hung_up.wait()
                        await ws.wait_closed()
                        outcome = await report
                    assert events.count("session.close") == 1
                    assert events[-1] == "session.close"
                    assert outcome["status"] == "completed" and outcome["reply"] == REPLY
                    assert phone.endings[scope]["ended_by"] == "agent"
                    assert phone.endings[scope]["transcript"][-2:] == [
                        {"speaker": "recipient", "text": REPLY},
                        {"speaker": "phone_agent", "text": "Merci, au revoir."},
                    ]
                    assert "Phone hangup requested (spoken_goodbye)" in caplog.text
                    assert "SIP session disconnected" in caplog.text
                    assert "Merci, au revoir." not in caplog.text
                    return
                await peer.disconnect(remote)
                outcome = await report
                assert outcome == {
                    "call_id": receipt["call_id"],
                    "status": "completed",
                    "reply": REPLY,
                }
                assert (
                    await phone.backend.get_call_status(scope, call_id=receipt["call_id"])
                    == outcome
                )
        finally:
            answer.set()
            first_word.set()
            ringing.set()
            await phone.close()
            await peer.close()


async def test_owner_can_switch_profile_for_one_call(qapp):
    from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QPushButton

    from roomkit_assistant.phone_profiles import PhoneProfile

    agents = (
        PhoneProfile(),
        PhoneProfile("Agenda", "openai_live", "gpt-live-1.1", "marin", "Ask about a meeting"),
    )
    request = PhoneRequest(
        "dial", "SIP", "Marie", "Ask Marie", agents, fixed=Contact("Marie", "101")
    )
    decision = asyncio.create_task(phone_tools.confirm(request))
    await asyncio.sleep(0)
    box = next(
        w
        for w in qapp.topLevelWidgets()
        if isinstance(w, QDialog) and w.isVisible() and w.objectName() == "phone_dialog"
    )
    chooser = box.findChild(QComboBox, "phone_call_profile")
    assert chooser.currentIndex() == 0
    chooser.setCurrentIndex(1)
    actions = box.findChild(QDialogButtonBox)
    assert actions.button(QDialogButtonBox.StandardButton.Cancel).isDefault()
    box.findChild(QPushButton, "phone_destination").click()
    assert await decision == PhoneChoice(request.fixed, agents[1])


def test_profile_cannot_override_line_or_secrets_and_does_not_mutate_conversation():
    from roomkit_assistant.phone_profiles import selected_profile

    row = {"name": "Agenda", "provider": "openai_live", "model": "gpt-live-1.1", "voice": "marin"}
    original = dict(provider="openai", conversation_mode="voice_channel", phone_host=LOCAL)
    settings = {"phone_profile": "Agenda", "phone_profiles": json.dumps([row])}
    applied = selected_profile(settings).apply(original)
    assert original["provider"] == "openai" and original["conversation_mode"] == "voice_channel"
    assert applied["provider"] == "openai_live" and applied["conversation_mode"] == "realtime"
    assert applied["openai_live_voice"] == "marin"
    assert applied["openai_live_model"] == "gpt-live-1.1"
    assert selected_profile({}).apply(original) == original
    for change in ({"phone_host": "another"}, {"openai_api_key": "x"}, {"provider": "unknown"}):
        settings["phone_profiles"] = json.dumps([{**row, **change}])
        with pytest.raises(ValueError):
            selected_profile(settings)


@pytest.mark.parametrize(
    "bad",
    [
        {"availability": ["vendredi."]},
        {"availability": ["Dimanche à 14h."]},
        {"callback_request": "Appelez le bureau"},
        {"availability": "jeudi", "callback_request": True},
        {"answer": False, "availability": [None]},
        {"availability": ["Oui."] * 5},
    ],
)
async def test_bad_quote_cannot_block_hangup_or_enter_report(bad):
    phone = Mock(tools={}, endings={})
    agent = phone_voice._Mission(phone, object(), "call")
    agent.record("Pas vendredi. Seulement samedi matin.")
    await agent.serve("finish_phone_call", bad)
    assert agent.done.done()
    assert agent.outcome("agent") == "Pas vendredi. Seulement samedi matin."
    assert phone.endings[agent.scope]["availability"] == []
    assert phone.endings[agent.scope]["callback_request"] is None


async def test_structured_fields_require_whole_recipient_turns():
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    from roomkit_tools import TelephonyScope

    phone = Mock(tools={}, endings={})
    agent = phone_voice._Mission(phone, TelephonyScope("r", "a", "q"), "call")
    time = "Pas vendredi. Seulement samedi matin."
    callback = "Pouvez-vous me rappeler ?"
    agent.record(time)
    await agent.serve(
        "finish_phone_call", {"availability": [time.lower(), time], "callback_request": callback}
    )
    assert agent.done.done()
    await agent.serve("finish_phone_call", {"availability": ["Fake"]})
    agent.record(callback)  # The recipient's final transcript arrives during teardown.
    reply = agent.outcome("agent")
    result = phone_tools.call_report(
        {"call_id": "call", "status": "completed", "reply": reply}, phone.endings[agent.scope]
    )
    assert result["availability"] == [time]
    assert result["callback_request"] == callback
    assert result["recipient_turns"] == 2
    assert result["reply_source"] == "recipient_transcript"


@pytest.mark.parametrize("quote", ["vendredi", "Je suis libre vendredi."])
async def test_report_preserves_later_corrections_and_negations(quote):
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    from roomkit_tools import TelephonyScope

    scope = TelephonyScope("r", "a", "q")
    phone = Mock(tools={}, endings={})
    agent = phone_voice._Mission(phone, scope, "call")
    agent.record("Je suis libre vendredi.")
    agent.record("Pardon, pas vendredi, samedi.")
    await agent.serve("finish_phone_call", {"answer": quote})
    assert agent.outcome("agent") == "Je suis libre vendredi. … Pardon, pas vendredi, samedi."
    assert phone.endings[scope]["reply_source"] == "recipient_transcript"


@pytest.mark.parametrize(
    "status,connected",
    [
        ("busy", False),
        ("rejected", False),
        ("no_answer", False),
        ("no_reply", True),
        ("failed", None),
        ("transferred", True),
        ("cancelled", None),
    ],
)
def test_call_report_keeps_connection_separate_from_a_reply(status, connected):
    report = phone_tools.call_report({"call_id": "call", "status": status, "reply": None}, {})
    assert report["status"] == status
    assert report["connected"] is connected
    assert report["reply_source"] == "none"
    assert report["availability"] == [] and report["callback_request"] is None


async def test_full_dialogue_is_independent_of_the_short_receipt():
    phone = Mock(tools={}, endings={})
    scope = object()
    mission = phone_voice._Mission(phone, scope, "call")
    expected = []
    mission.record("tool output", role="tool")
    mission.record("private prompt", role="system")
    for i in range(21):
        question = f"Question {i}?"
        answer = f"{i} " + ("é" * (4200 if i == 0 else 180))
        mission.record(question, role="assistant")
        mission.record(answer)
        expected.extend(
            [
                {"speaker": "phone_agent", "text": question},
                {"speaker": "recipient", "text": answer},
            ]
        )
    await mission.serve("finish_phone_call", {})
    reply = mission.outcome("agent")
    assert len(reply.encode()) <= 4096
    report = phone_tools.call_report({"status": "completed", "reply": reply}, phone.endings[scope])
    assert report["transcript"] == expected
    assert report["recipient_turns"] == 21


async def test_full_dialogue_retains_verified_answer_before_a_goodbye():
    phone = Mock(tools={}, endings={})
    scope = object()
    mission = phone_voice._Mission(phone, scope, "call")
    question = "Êtes-vous libre pour le restaurant demain ?"
    mission.record(question, role="assistant")
    mission.record("Oui.")
    mission.record("Merci et bonne soirée.", role="assistant")
    mission.record("Salut.")
    await mission.serve("finish_phone_call", {"availability": ["Oui"], "answer": "Salut."})
    reply = mission.outcome("agent")
    report = phone_tools.call_report({"status": "completed", "reply": reply}, phone.endings[scope])
    assert report["availability"] == ["Oui."]
    assert report["transcript"] == [
        {"speaker": "phone_agent", "text": question},
        {"speaker": "recipient", "text": "Oui."},
        {"speaker": "phone_agent", "text": "Merci et bonne soirée."},
        {"speaker": "recipient", "text": "Salut."},
    ]


@pytest.mark.parametrize("action", ["dial", "transfer"])
async def test_sip_owner_selects_an_extension_in_one_click(engine, qapp, qtbot, action):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton

    pytest.importorskip("aiosipua")
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    from roomkit_tools import TelephonyScope

    settings = dict(
        phone_enabled=True,
        phone_host=LOCAL,
        phone_port="5060",
        phone_user="home",
        phone_contacts="Chloé = 101\nChloe D. = 102\nChloe = 101\nChloe = sip:bad@example.com",
    )
    save_settings(settings)
    engine._clients.phone = phone = phone_tools.PhoneTools(engine, settings, frozenset())
    scope = TelephonyScope(engine._room_id, "ai", "request")
    try:
        if action == "transfer" and "telephony_blind_transfer" not in phone.tools:
            pytest.skip("SIP backend without transfer support")
        task = asyncio.create_task(phone.authorize(scope, action, "chloe", None, "Ask Chloé"))
        await wait_for(lambda: qapp.activeModalWidget() is not None)
        dialog = qapp.activeModalWidget()
        assert dialog.objectName() == "phone_dialog"
        buttons = dialog.findChildren(QPushButton, "phone_destination")
        assert len(buttons) == 2
        verb = "Call" if action == "dial" else "Transfer"
        assert buttons[1].accessibleName() == f"{verb} Chloe D. 102"
        assert not task.done()
        qtbot.mouseClick(buttons[1], Qt.MouseButton.LeftButton)
        assert await asyncio.wait_for(task, 1) == f"sip:102@{LOCAL}:5060"
        assert qapp.activeModalWidget() is None
    finally:
        await phone.close()


@pytest.mark.parametrize("touch", [False, True])
async def test_one_conversation_can_call_on_both_services(qapp, qtbot, monkeypatch, touch):
    """Run real SIP on loopback, then the WhatsApp line with a simulated linked device."""
    pytest.importorskip("aiosipua")
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    pytest.importorskip("roomkit_providers.whatsapp.personal")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton
    from roomkit.core.exceptions import ToolRefusedError
    from roomkit.tools.context import ToolCallContext, tool_turn_context
    from roomkit.voice.backends import SIPVoiceBackend

    port, rtp = ports()
    sip = SIPVoiceBackend(
        local_sip_addr=(LOCAL, port),
        local_rtp_ip=LOCAL,
        rtp_port_start=rtp,
        rtp_port_end=rtp + 2,
    )
    incoming = []
    sip.on_call(incoming.append)
    number = "+12025550123"
    wa = Mock(state="ready", finished=False, failure=None, hangup_status="acknowledged")
    wa.dial.side_effect = lambda _: setattr(wa, "state", "answered")
    wa.close.side_effect = lambda: setattr(wa, "finished", True)
    wa.read.return_value = None
    wa.write.return_value = True
    device = Mock(label="WhatsApp · ••••2222", load_contacts=AsyncMock())
    device.find_contacts.return_value = [("Chloé", number)]
    device.connect.return_value = wa
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    agents = [MockRealtimeProvider(), MockRealtimeProvider()]
    monkeypatch.setattr(
        phone_voice,
        "build_realtime_provider",
        Mock(side_effect=[(agent, "", "mock") for agent in agents]),
    )
    settings = dict(
        phone_enabled=True,
        phone_transport="whatsapp",
        phone_host=LOCAL,
        phone_user="home",
        phone_port=str(port),
        phone_codec="PCMU",
        phone_contacts="Chloé = 101",
        conversation_mode="realtime",
        provider="openai",
    )
    save_settings(settings)
    engine = Mock(_room_id="test", _session_settings=settings, in_call=False, is_text=False)
    engine._session_kit.kit.deliver = AsyncMock(return_value=Mock(status="sent"))
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, settings, frozenset())

    async def invoke(key, tool, **args):
        ctx = ToolCallContext(room_id=phone.room, channel_id="assistant", tool_call_id=key)
        with tool_turn_context(room_id=phone.room, call=ctx):
            return json.loads(await phone.call("telephony_" + tool, args))

    await sip.start()
    try:
        definitions = {tool["name"]: tool for tool in phone.definitions()}
        schema = definitions["telephony_call"]["parameters"]
        assert schema["properties"]["service"]["enum"] == ["sip", "whatsapp", None]
        assert "service" not in schema["required"]
        assert "2222" not in str(definitions) and LOCAL not in str(definitions)
        for i, service in enumerate(("sip", "whatsapp")):
            args = {"contact": "Chloe", "service": service, "goal": "Ask about Friday"}
            attempt = asyncio.create_task(invoke(f"call{i}", "call", **args))
            await wait_for(
                lambda task=attempt: qapp.activeModalWidget() is not None or task.done()
            )
            if attempt.done():
                await attempt
            dialog = qapp.activeModalWidget()
            await wait_for(lambda box=dialog: box.findChild(QPushButton, "phone_destination"))
            (button,) = dialog.findChildren(QPushButton, "phone_destination")
            assert not dialog.findChildren(QPushButton, "phone_route")
            assert (number if i else "101") in button.accessibleName()
            if not i:
                device.load_contacts.assert_not_called()
                device.connect.assert_not_called()
            # Editing the other service does not change or revoke this approval.
            save_settings({"phone_transport": "sip" if i else "whatsapp"})
            qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
            receipt = await asyncio.wait_for(attempt, 2)
            assert receipt["service"] == service and receipt["outcome_pending"]
            target = {"call_id": receipt["call_id"]}
            await wait_for(lambda agent=agents[i]: agent.injected_texts)
            status = await invoke(f"active{i}", "get_call_status", **target)
            assert status["service"] == service and status["status"] == "answered"
            with pytest.raises(ToolRefusedError, match="already in progress"):
                await invoke(
                    f"overlap{i}",
                    "call",
                    contact="Chloe",
                    service="sip" if i else "whatsapp",
                    goal="Ask about Friday",
                )
            assert qapp.activeModalWidget() is None
            assert len(incoming) == 1
            assert wa.dial.call_count == i
            config = next(c.args for c in agents[i].calls if c.method == "connect")
            assert ("telephony_send_dtmf" in str(config["tools"])) == (service == "sip")
            if i:
                with pytest.raises(ToolRefusedError, match="SIP"):
                    await invoke("tones", "send_dtmf", digits="1", **target)
            else:
                first = target
            if touch:
                engine.state = EngineState.ACTIVE
                engine._disabled_tools = frozenset()
                assert phone.cards.current.service == ("WhatsApp" if i else "SIP")
                assert phone.cards.current.status == "answered"
                await phone.cards.hang_up(phone.cards.current)
            else:
                await invoke(f"stop{i}", "hangup", **target)
            assert phone.cards.current.status == "ending"
            await wait_for(lambda cid=receipt["call_id"]: cid in phone._results)
            assert phone.cards.current.status == "cancelled"
            report = await invoke(f"report{i}", "get_call_status", **target)
            assert report["service"] == service and report["status"] == "cancelled"
        assert (await invoke("previous", "get_call_status", **first))["service"] == "sip"
        wa.dial.assert_called_once_with(number)
        assert wa.finished
    finally:
        await phone.close()
        await sip.close()


@pytest.mark.parametrize(
    "ending",
    [
        "partial",
        "thanks",
        "quote",
        "question",
        "new_speech",
        "correction",
        "continued",
        "before_answer",
        "closed",
    ],
)
async def test_phone_goodbye_does_not_cut_an_open_conversation(monkeypatch, ending):
    from roomkit_assistant import phone_live

    monkeypatch.setattr(phone_live, "_GOODBYE_GRACE", 0.01)
    provider, session, finish = MockRealtimeProvider(), Mock(), Mock()
    guard = phone_live.SpokenGoodbye(provider, finish)
    if ending != "before_answer":
        await provider.simulate_transcription(session, "Ça va merci", role="user")
    message = {
        "thanks": "Merci beaucoup !",
        "quote": "Il m'a demandé de dire au revoir.",
        "question": "Au revoir ?",
    }.get(ending, "Merci, au revoir.")
    await provider.simulate_transcription(session, message, is_final=ending != "partial")
    if ending == "new_speech":
        await provider.simulate_speech_start(session)
    elif ending == "correction":
        await provider.simulate_speech_start(session)
        await provider.simulate_transcription(session, "Attendez, plutôt samedi.", role="user")
    elif ending == "continued":
        await provider.simulate_response_start(session)
    elif ending == "closed":
        guard.cancel()
    await asyncio.sleep(0.03)
    finish.assert_not_called()
    guard.cancel()


@pytest.mark.parametrize("explicit", [False, True])
async def test_phone_goodbye_and_tool_share_one_end_request(monkeypatch, caplog, explicit):
    from roomkit_assistant import phone_live

    caplog.set_level("INFO")
    monkeypatch.setattr(phone_live, "_GOODBYE_GRACE", 0.01)
    provider, session = MockRealtimeProvider(), Mock()
    mission = phone_voice._Mission(Mock(tools={}), "scope", "call")
    guard = phone_live.SpokenGoodbye(provider, lambda: mission.finish("spoken_goodbye"))
    await provider.simulate_transcription(session, "Oui", role="user")
    await provider.simulate_transcription(session, "Merci et au revoir !")
    await provider.simulate_speech_start(session)
    await provider.simulate_transcription(session, "Au revoir", role="user")
    if explicit:
        await mission.serve("finish_phone_call", {})
    await asyncio.sleep(0.03)
    assert mission.done.result() == ("finish_phone_call" if explicit else "spoken_goodbye")
    await mission.serve("finish_phone_call", {})
    assert caplog.text.count("Phone hangup requested") == 1
    guard.cancel()
