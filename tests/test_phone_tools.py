"""Scripted models, real phone tools and loopback-only SIP endpoints."""

import asyncio
import secrets
import socket
from contextlib import ExitStack
from unittest.mock import AsyncMock, Mock

import pytest
from roomkit.providers.ai import AIResponse, AIToolCall, MockAIProvider
from roomkit.voice.realtime import MockRealtimeProvider, MockRealtimeTransport
from roomkit.voice.stt.mock import MockSTTProvider
from roomkit.voice.tts.mock import MockTTSProvider

from roomkit_assistant import phone_tools, phone_voice
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_realtime import _RealtimeMedia
from roomkit_assistant.settings import save_settings
from roomkit_assistant.toolset import SESSION_TOOLS, reachable_mcp_tools

LOCAL = "127.0.0.1"
REPLY = "Vendredi à 15 h."


def test_directory_and_isolation():
    from roomkit_tools import AccessRefusedError

    assert phone_tools.resolve("Marie = 101", "marie", None) == "101"
    for value in ("", "Marie = sip:123@evil", "Marie=123\nMarie=456", "Marie=12;345"):
        with pytest.raises(AccessRefusedError):
            phone_tools.resolve(value, "Marie", None)
    assert set(phone_tools.PHONE_TOOLS) <= SESSION_TOOLS
    assert not reachable_mcp_tools([], [], [{"name": n} for n in phone_tools.PHONE_TOOLS])[0]


@pytest.fixture
async def engine(qapp, monkeypatch):
    engine = Engine()
    monkeypatch.setattr(engine, "_finalize_event_loop", AsyncMock())
    monkeypatch.setattr(engine, "_open_file_and_web_tools", AsyncMock(return_value=[]))
    monkeypatch.setattr("roomkit_assistant.engine.desktop_tools", lambda: [])
    yield engine
    await engine.shutdown()


def ports():
    with ExitStack() as stack:
        selected = []
        while len(selected) < 2:
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            sock.bind((LOCAL, 0))
            port = sock.getsockname()[1]
            if port % 2 == 0:
                selected.append(port)
        return selected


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
    from roomkit.voice.backends import SIPVoiceBackend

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
    approval = AsyncMock(return_value=True)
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
            await wait_for(lambda: results)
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
        assert results and results[0].status == "completed", results
        phone = engine._phone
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
                approval.return_value = False
                await provider.simulate_tool_call(
                    agent, "handoff", "telephony_blind_transfer", {"contact": "Desk"}
                )
                await wait_for(lambda: approval.await_count == 2)
                assert approval.await_args.args == (
                    "transfer",
                    f"102 via {LOCAL}:{callee}",
                    request.arguments["goal"],
                )
                assert not hung_up.is_set()
            await provider.simulate_transcription(agent, "Allô", role="user")
            await provider.simulate_transcription(agent, "Private agent words", role="assistant")
            await provider.simulate_transcription(agent, "unfinished", role="user", is_final=False)
            await provider.simulate_transcription(agent, REPLY, role="user")
            if ending == "quote":
                await provider.simulate_tool_call(
                    agent, "finish", "finish_phone_call", {"answer": REPLY}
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
        assert "Private agent words" not in report and "unfinished" not in report
        assert "no_reply" not in report
        if ending != "quote":
            assert "recipient_transcript" in report and ending in report
        assert phone.backend._active is None
        stored = next(iter(phone.backend._calls.values()))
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
    from PySide6.QtWidgets import QMessageBox

    decision = asyncio.create_task(phone_tools.confirm("dial", "101", "Ask when she is free"))
    await asyncio.sleep(0)
    box = next(w for w in qapp.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible())
    assert box.standardButton(box.defaultButton()) == QMessageBox.StandardButton.Cancel
    box.reject()
    assert not await asyncio.wait_for(decision, 1)


@pytest.mark.parametrize("revoke", [True, False])
async def test_declined_or_revoked_call_never_opens_a_line(engine, monkeypatch, revoke):
    pytest.importorskip("aiosipua")
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    from roomkit_tools import AccessRefusedError, TelephonyScope

    async def approve(*args):
        if revoke:
            save_settings({"phone_enabled": False})
        return revoke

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
    engine._phone = phone = phone_tools.PhoneTools(engine, settings, frozenset())
    scope = TelephonyScope(engine._room_id, "ai", "request")
    line = AsyncMock()
    monkeypatch.setattr(phone.backend, "_line", line)
    with pytest.raises(AccessRefusedError, match="declined"):
        await phone.backend.dial(
            scope, contact="Marie", phone_number=None, goal="Ask when she is free"
        )
    line.assert_not_called()
    assert phone.backend._active is None


async def test_phone_agent_requires_recipient_words_and_cannot_use_desktop():
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    from roomkit.core.exceptions import ToolRefusedError
    from roomkit_tools import TelephonyScope

    mission = phone_voice._Mission(Mock(tools={}), TelephonyScope("room", "ai", "req"), "call")
    mission.heard.append("Bonjour.")
    with pytest.raises(ToolRefusedError):
        await mission.serve("finish_phone_call", {"answer": "Friday at three"})
    with pytest.raises(ToolRefusedError):
        await mission.serve("read_file", {"path": "anything"})
    assert not mission.done.done()
    await mission.serve("finish_phone_call", {})
    assert await mission.done is None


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


@pytest.mark.parametrize("result", ["answered", "instant", "busy", "cancelled", "provider_failed"])
async def test_live_protocol_during_ring_and_hangup(engine, monkeypatch, caplog, result):
    """Real GPT-Live adapter, local WebSocket and SIP peers, no model service."""
    import base64
    import json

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
    peer.on_audio_received(lambda _, frame: received.append(frame.data))

    async def delay_answer(call):
        ringing.set()
        await answer.wait()
        return None if result in ("answered", "instant") else (486, "Busy Here")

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
    )
    save_settings({"phone_enabled": True})
    engine._session_settings = settings
    monkeypatch.setattr(phone_tools, "confirm", AsyncMock(return_value=True))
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
        engine._phone = phone = phone_tools.PhoneTools(engine, settings, frozenset())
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
                assert events == ["session.start"]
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
                    await (await ws.ping())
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
                    assert events == ["session.start", "session.close"]
                    assert not connected.done()
                    return
                remote = await connected
                await wait_for(lambda: "session.instructions.append" in events)
                assert events.count("session.instructions.append") == 1
                assert "session.commentary.append" not in events
                assert f"preconnected={result != 'instant'}" in caplog.text
                backend = session["delegation"]["responses"]
                assert "telephony_hangup" in session["instructions"]
                assert settings["phone_instructions"] in session["instructions"]
                assert "telephony_hangup" in backend["instructions"]
                assert "end_conversation" not in backend["instructions"]
                assert {t.get("name") for t in backend["tools"]} == {
                    "telephony_hangup",
                    "finish_phone_call",
                    "telephony_send_dtmf",
                    "telephony_blind_transfer",
                }
                await output(ws, b"\x00\x20" * 7200)
                await wait_for(lambda: len(received) >= 5)
                assert "answer_to_audio_ms=" in caplog.text
                assert pcm16_has_activity(received[0])
                if result != "instant":
                    await peer.send_audio(remote, b"\x00\x20" * 3200)
                await wait_for(lambda: "session.input_audio.append" in events)
                await ws.send(
                    json.dumps({"type": "session.input_transcript.delta", "delta": REPLY})
                )
                await speech.wait()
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
