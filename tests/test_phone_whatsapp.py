"""Outbound WhatsApp checks with simulated QR codes, recipients and models."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest
import roomkit_tools
from PySide6.QtWidgets import QLabel
from roomkit.tools.context import ToolCallContext, tool_turn_context
from roomkit.voice import VoiceSessionState
from roomkit.voice.realtime import MockRealtimeProvider

from roomkit_assistant import phone_tools, phone_voice
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.phone_contacts import Contact, PhoneChoice
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.widgets.settings.integrations_page import IntegrationsPage

NUMBER = "+12025550123"
GOAL = "Ask Marie when she is free"
SETTINGS = {
    "phone_enabled": True,
    "phone_transport": "whatsapp",
    "phone_contacts": f"Marie = {NUMBER}\nReception = 101",
    "provider": "openai",
    "conversation_mode": "realtime",
}


def test_open_accounts_and_preserve_sip_without_module(qapp, monkeypatch):
    unavailable = Mock(side_effect=phone_tools.PhoneSetupError("Install the provider"))
    monkeypatch.setattr(phone_tools, "whatsapp_device", unavailable)
    page = IntegrationsPage(
        {**load_settings(), "phone_host": "trunk.example", "phone_enabled": True}
    )
    accounts = page.communications
    unavailable.assert_not_called()
    page.tabs.bar.setCurrentIndex(1)
    assert not accounts.sip.content.isVisibleTo(accounts)
    assert not accounts.configure.isVisibleTo(accounts)
    accounts.whatsapp_enabled.click()
    accounts.configure.click()
    assert not accounts.whatsapp.button.isEnabled()
    assert "Install" in accounts.whatsapp.status.text()
    saved = page.get_settings()
    assert saved["phone_host"] == "trunk.example"
    with pytest.raises(phone_tools.PhoneSetupError):
        phone_tools.PhoneTools(Mock(), saved, frozenset())
    accounts.back.click()
    accounts.sip.button.click()
    assert accounts.sip.content.isVisibleTo(accounts)
    assert not accounts.whatsapp.isVisibleTo(page)
    accounts.configure.click()
    assert accounts.whatsapp.isVisibleTo(page)
    page.deleteLater()


def test_pairing_uses_local_qr_and_saves_no_secrets(qtbot, monkeypatch):
    storage = pytest.importorskip("roomkit_providers.whatsapp.personal.device")
    client = Mock(state="qr", qr="SYNTHETIC-QR", finished=False)
    factory = Mock(return_value=client)
    monkeypatch.setattr(storage, "Session", factory)
    page = IntegrationsPage({**load_settings(), **SETTINGS})
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(1)
    page.communications.whatsapp_enabled.setChecked(True)
    page.communications.configure.click()
    link = page.communications.whatsapp
    factory.assert_not_called()
    link.button.click()
    device = phone_tools.whatsapp_device()
    (device.directory / "device.db").touch()
    qr = link._dialog.findChild(QLabel, "phone_whatsapp_qr")
    qtbot.waitUntil(lambda: not qr.pixmap().isNull(), timeout=3000)
    client.state, client.account = "ready", "15550002222"
    qtbot.waitUntil(lambda: client.close.called, timeout=3000)
    client.state, client.finished = "closed", True
    qtbot.waitUntil(lambda: link._dialog is None, timeout=3000)
    assert "2222" in link.status.text()
    saved = json.dumps(page.get_settings())
    assert "15550002222" not in saved and "SYNTHETIC-QR" not in saved
    client.dial.assert_not_called()


@pytest.fixture
def engine(qapp):
    pytest.importorskip("roomkit_tools.roomkit_telephony")
    save_settings(SETTINGS)
    host = Mock(_room_id="room", _session_settings=SETTINGS, in_call=False, is_text=False)
    host._session_kit.kit.deliver = AsyncMock(return_value=Mock(status="sent"))
    return host


@pytest.mark.parametrize("permission", ["whatsapp_enabled", "phone_whatsapp_enabled"])
async def test_decline_extension_and_revoked_approval_never_open_a_line(
    engine, monkeypatch, permission
):
    device = Mock(label="WhatsApp · ••••2222")
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    device.find_contacts.return_value = []
    approval = AsyncMock(return_value=None)
    monkeypatch.setattr(phone_tools, "confirm", approval)
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, SETTINGS, frozenset())
    assert set(phone.tools) == {
        "telephony_call",
        "telephony_get_call_status",
        "telephony_hangup",
        "whatsapp_find_contact",
    }

    async def dial(contact, key):
        with pytest.raises(roomkit_tools.AccessRefusedError):
            await phone.backend.dial(
                roomkit_tools.TelephonyScope("room", "assistant", key),
                contact=contact,
                phone_number=None,
                goal=GOAL,
            )

    await dial("Reception", "extension")
    (request,) = approval.await_args.args
    assert request.matches(request.query) == []
    approval.reset_mock()
    await dial("Marie", "declined")
    assert phone.cards.current is None
    approval.assert_awaited_once()
    (request,) = approval.await_args.args
    assert request.service == device.label and request.goal == GOAL
    assert request.matches(request.query)[0].number == NUMBER

    async def switch(request):
        save_settings({permission: False})
        return PhoneChoice(request.matches(request.query)[0])

    approval.side_effect = switch
    await dial("Marie", "revoked")
    device.connect.assert_not_called()
    await phone.close()


async def wait_for(predicate):
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize(
    "ending",
    [
        "agent",
        "owner",
        "touch",
        "recipient",
        "model",
        "local_only",
        "ack_timeout",
        "ack_error",
        "sent",
    ],
)
async def test_approved_call_with_roomkit_tools(engine, monkeypatch, ending):
    provider = pytest.importorskip("roomkit_providers.whatsapp.personal")
    account = provider.WhatsAppDevice(phone_tools.whatsapp_device().directory)
    account.account = "15550002222"
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: account)
    peer = Mock(state="ready", finished=False)
    peer.dial.side_effect = lambda _: setattr(peer, "state", "dialing")
    peer.close.side_effect = lambda: setattr(peer, "finished", True)
    peer.read.return_value = None
    peer.write.return_value = True
    connect = Mock(return_value=peer)
    monkeypatch.setattr(account, "connect", connect)
    model = MockRealtimeProvider()
    monkeypatch.setattr(
        phone_voice, "build_realtime_provider", lambda *a, **k: (model, "", "mock")
    )

    async def approve(request):
        assert (request.action, request.service, request.goal) == ("dial", account.label, GOAL)
        connect.assert_not_called()
        return PhoneChoice(request.matches(request.query)[0])

    monkeypatch.setattr(phone_tools, "confirm", approve)
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, SETTINGS, frozenset())

    async def invoke(request, tool, **args):
        ctx = ToolCallContext(room_id=phone.room, channel_id="assistant", tool_call_id=request)
        with tool_turn_context(room_id=phone.room, call=ctx):
            return json.loads(await phone.call("telephony_" + tool, args))

    try:
        receipt = await invoke("call", "call", contact="Marie", goal=GOAL)
        assert receipt["status"] == "accepted"
        assert phone.cards.current.status == "accepted"
        assert phone.cards.current.service == "WhatsApp"
        assert phone.cards.current.contact == "Marie"
        assert NUMBER not in repr(phone.cards.current)
        target = {"call_id": receipt["call_id"]}
        phone.track_call(receipt["call_id"], "row")
        await wait_for(lambda: peer.dial.called)
        engine._show_tool_result.assert_not_called()
        peer.dial.assert_called_once_with(NUMBER)
        assert (await invoke("waiting", "get_call_status", **target))["status"] == "dialing"
        assert not model.injected_texts
        if ending == "touch":
            engine.state = EngineState.ACTIVE
            engine._disabled_tools = frozenset()
            await phone.cards.hang_up(phone.cards.current)
            assert phone.cards.current.status == "ending"
        elif ending == "owner":
            await invoke("stop", "hangup", **target)
        else:
            peer.state = "answered"
            await wait_for(lambda: model.injected_texts)
            assert phone.cards.current.status == "answered"
            agent = next(iter(model._sessions.values()))
            assert agent.metadata["transport_sample_rate"] == 16000
            assert (await invoke("active", "get_call_status", **target))["status"] == "answered"
            await model.simulate_audio(agent, b"\x00\x20" * 2880)
            await wait_for(lambda: any(any(c.args[0]) for c in peer.write.call_args_list))
            frames = [b"\x00\x20" * 960]
            peer.read.side_effect = lambda: frames.pop() if frames else None
            await wait_for(lambda: model.sent_audio)
            await model.simulate_transcription(agent, "Friday", role="user")
            if ending == "model":
                # The provider's connection drops: nobody can end the call any more.
                agent.state = VoiceSessionState.ENDED
            elif ending != "recipient":
                peer.hangup_status = "acknowledged" if ending == "agent" else ending
                await model.simulate_tool_call(
                    agent, "finish", "finish_phone_call", {"answer": "Friday"}
                )
            else:
                peer.state = "ended"
        await wait_for(lambda: engine._session_kit.kit.deliver.called)
        report = await invoke("final", "get_call_status", **target)
        assert phone.cards.current.status == report["status"]
        assert phone.cards.current.warning == report.get("hangup_warning", "")
        cancelled = ending in ("owner", "touch")
        assert report["status"] == ("cancelled" if cancelled else "completed")
        engine._show_tool_result.assert_called_once()
        row = engine._show_tool_result.call_args.args[0]
        assert row.call_id == "row" and row.status == report["status"]
        assert report["connected"] is not cancelled
        assert "Friday" not in row.text and GOAL not in row.text
        if not cancelled:
            assert report["reply"] == "Friday"
            assert {"speaker": "recipient", "text": "Friday"} in report["transcript"]
            assert report["ended_by"] == {
                "recipient": "disconnected",
                "model": "phone_agent_disconnected",
            }.get(ending, "agent")
        if ending in ("local_only", "ack_timeout", "ack_error", "sent"):
            assert report["hangup_status"] == ending
            engine.session_notice.emit.assert_called_once_with(report["hangup_warning"])
            assert "other phone may still be connected" in report["hangup_warning"]
            assert json.loads(row.text)["hangup_status"] == ending
        elif ending == "agent":
            assert report["hangup_status"] == "acknowledged"
            assert "hangup_warning" not in report
            engine.session_notice.emit.assert_not_called()
        assert peer.finished
        peer.dial.assert_called_once_with(NUMBER)
    finally:
        await phone.close()


async def test_whatsapp_with_separate_transcription_and_synthesis(engine, monkeypatch):
    from roomkit.providers.ai import AIResponse, AIToolCall, MockAIProvider
    from roomkit.voice.pipeline.vad import VADEvent, VADEventType
    from roomkit.voice.pipeline.vad.mock import MockVADProvider
    from roomkit.voice.stt.mock import MockSTTProvider
    from roomkit.voice.tts.mock import MockTTSProvider

    pytest.importorskip("roomkit_providers.whatsapp.personal")
    settings = {
        **SETTINGS,
        "conversation_mode": "voice_channel",
        "vc_llm_provider": "anthropic",
        "vc_tts_provider": "local",
        "vc_stt_provider": "local",
    }
    engine._session_settings = settings
    peer = Mock(state="ready", finished=False)
    peer.dial.side_effect = lambda _: setattr(peer, "state", "answered")
    peer.close.side_effect = lambda: setattr(peer, "finished", True)
    peer.read.return_value = None
    device = Mock(label="WhatsApp · ••••2222")
    device.connect.return_value = peer
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    monkeypatch.setattr(
        phone_tools, "confirm", AsyncMock(return_value=PhoneChoice(Contact("Marie", NUMBER)))
    )
    stt, tts = MockSTTProvider(["Friday"]), MockTTSProvider()
    engine._build_stt = AsyncMock(return_value=(stt, "local"))
    engine._build_tts = AsyncMock(return_value=(tts, 16000))
    engine._build_vc_vad.return_value = MockVADProvider(
        [
            VADEvent(type=VADEventType.SPEECH_START),
            None,
            VADEvent(type=VADEventType.SPEECH_END, audio_bytes=b"\x00\x20" * 8000),
        ]
    )
    model = MockAIProvider(
        ai_responses=[
            AIResponse(content="When are you free?"),
            AIResponse(
                content="",
                tool_calls=[
                    AIToolCall(id="done", name="finish_phone_call", arguments={"answer": "Friday"})
                ],
            ),
            AIResponse(content="Thanks."),
        ]
    )
    monkeypatch.setattr(phone_voice, "create_ai_provider", Mock(return_value=model))
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, settings, frozenset())
    scope = roomkit_tools.TelephonyScope("room", "assistant", "call")
    try:
        receipt = await phone.backend.dial(scope, contact="Marie", phone_number=None, goal=GOAL)
        await wait_for(lambda: any(any(c.args[0]) for c in peer.write.call_args_list))
        frames = [b"\x00\x20" * 960] * 5
        peer.read.side_effect = lambda: frames.pop() if frames else None
        await wait_for(lambda: engine._session_kit.kit.deliver.called)
        assert stt.calls and tts.calls
        result = json.loads(phone._results[receipt["call_id"]])
        assert result["status"] == "completed" and result["reply"] == "Friday"
        # No signaling result is available with this older provider.
        assert result["hangup_status"] == "unknown"
        engine.session_notice.emit.assert_called_once_with(result["hangup_warning"])
        assert result["transcript"][:2] == [
            {"speaker": "phone_agent", "text": "When are you free?"},
            {"speaker": "recipient", "text": "Friday"},
        ]
        assert peer.finished
    finally:
        await phone.close()


async def test_search_only_returns_private_reference_and_never_approves_a_call(
    engine, monkeypatch, qapp, tmp_path
):
    from PySide6.QtWidgets import QPushButton
    from roomkit.core.exceptions import ToolRefusedError

    provider = pytest.importorskip("roomkit_providers.whatsapp.personal")
    (tmp_path / "device.db").touch()
    (tmp_path / "account").write_text("15550002222")
    device = provider.WhatsAppDevice(tmp_path)
    peer = Mock(
        state="ready",
        finished=True,
        contacts=[("Chloé A", "+12025550122"), ("Chloé B", NUMBER)],
    )
    monkeypatch.setattr(device, "connect", Mock(return_value=peer))
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, SETTINGS, frozenset())

    async def invoke(tool, actor="assistant", **args):
        ctx = ToolCallContext(room_id=phone.room, channel_id=actor, tool_call_id=tool)
        with tool_turn_context(room_id=phone.room, call=ctx):
            return json.loads(await phone.call(tool, args))

    try:
        task = asyncio.create_task(invoke("whatsapp_find_contact", query="Chloe"))
        await wait_for(lambda: qapp.activeModalWidget() is not None)
        dialog = qapp.activeModalWidget()
        await wait_for(lambda: len(dialog.findChildren(QPushButton, "phone_destination")) == 2)
        button = dialog.findChildren(QPushButton, "phone_destination")[1]
        assert button.accessibleName() == f"Choose Chloé B {NUMBER}"
        button.click()
        result = await task
        assert list(result) == ["contact"] and result["contact"].startswith("wa-")
        assert "Chlo" not in str(result) and "1202555" not in str(result)
        peer.dial.assert_not_called()
        approve = AsyncMock(return_value=None)
        monkeypatch.setattr(phone_tools, "confirm", approve)
        with pytest.raises(ToolRefusedError):
            await invoke("telephony_call", actor="other", contact=result["contact"], goal=GOAL)
        approve.assert_not_called()
        with pytest.raises(ToolRefusedError):
            await invoke("telephony_call", contact=result["contact"], goal=GOAL)
        approve.assert_awaited_once()
        (request,) = approve.await_args.args
        assert request.action == "dial" and request.goal == GOAL
        assert request.fixed.name == "Chloé B" and request.fixed.number == NUMBER
        assert not request.sources
        peer.dial.assert_not_called()
        device.connect.assert_called_once()
    finally:
        await phone.close()


@pytest.mark.parametrize("multiple", [False, True])
async def test_call_by_name_is_one_click_with_automatic_contacts(
    engine, monkeypatch, qapp, tmp_path, qtbot, multiple
):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton

    provider = pytest.importorskip("roomkit_providers.whatsapp.personal")
    (tmp_path / "device.db").touch()
    (tmp_path / "account").write_text("15550002222")
    device = provider.WhatsAppDevice(tmp_path)
    contacts = [("Chloé", NUMBER), ("Chloé alias", NUMBER)]
    if multiple:
        contacts.insert(0, ("Chloé", "+12025550122"))
    snapshot = Mock(state="ready", finished=True, contacts=contacts)
    peer = Mock(state="ready", finished=False, failure=None, hangup_status=None)
    peer.dial.side_effect = lambda _: setattr(peer, "state", "dialing")
    peer.close.side_effect = lambda: setattr(peer, "finished", True)
    connect = Mock(side_effect=[snapshot, peer])
    monkeypatch.setattr(device, "connect", connect)
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    model = MockRealtimeProvider()
    monkeypatch.setattr(
        phone_voice, "build_realtime_provider", lambda *a, **k: (model, "", "mock")
    )
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, SETTINGS, frozenset())

    async def dial():
        ctx = ToolCallContext(room_id=phone.room, channel_id="assistant", tool_call_id="req")
        with tool_turn_context(room_id=phone.room, call=ctx):
            return await phone.call("telephony_call", {"contact": "Chloe", "goal": GOAL})

    try:
        task = asyncio.create_task(dial())
        await wait_for(lambda: qapp.activeModalWidget() is not None)
        dialog = qapp.activeModalWidget()
        await wait_for(lambda: dialog.findChildren(QPushButton, "phone_destination"))
        buttons = dialog.findChildren(QPushButton, "phone_destination")
        assert len(buttons) == (2 if multiple else 1)
        snapshot.load_contacts.assert_called_once()
        snapshot.close.assert_called_once()
        peer.dial.assert_not_called()
        assert not task.done()
        assert buttons[-1].accessibleName() == f"Call Chloé {NUMBER}"
        qtbot.mouseClick(buttons[-1], Qt.MouseButton.LeftButton)
        receipt = await asyncio.wait_for(task, 1)
        assert json.loads(receipt)["owner_approved"]
        assert "Chlo" not in receipt and NUMBER not in receipt
        assert qapp.activeModalWidget() is None
        await wait_for(lambda: peer.dial.called)
        peer.dial.assert_called_once_with(NUMBER)
        assert connect.call_count == 2
    finally:
        await phone.close()


@pytest.mark.parametrize("ending", ["failed", "recipient", "agent", "hangup"])
async def test_approved_call_in_live_session(engine, monkeypatch, caplog, ending):
    """Keep the tool open through the receipt, even if GPT-Live connects first."""
    import base64

    import websockets

    from roomkit_assistant.engine_tools import ToolMixin

    pytest.importorskip("roomkit_providers.whatsapp.personal")
    caplog.set_level("INFO")
    engine._clients.mcp = None
    engine._tool_intents = {}
    engine._session_settings = settings = {
        **SETTINGS,
        "provider": "openai_live",
        "openai_api_key": "test-only",
    }
    answered = ending != "failed"
    peer = Mock(state="ready", finished=False, failure=None, hangup_status=None)
    closed_before_model = []

    def close_line():
        peer.finished = True
        if ending in ("agent", "hangup"):
            peer.hangup_status = "acknowledged"

    peer.close.side_effect = close_line
    device = Mock(label="WhatsApp · ••••2222")
    device.connect.return_value = peer
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    monkeypatch.setattr(
        phone_tools, "confirm", AsyncMock(return_value=PhoneChoice(Contact("Marie", NUMBER)))
    )
    original = phone_voice.build_realtime_provider
    ready = asyncio.Event()
    heard = asyncio.Event()
    asked = asyncio.Event()
    thanked = asyncio.Event()
    goodbye = asyncio.Event()
    question = "Êtes-vous libre pour le restaurant demain ?"
    thanks = "Merci et à demain."
    frames = []
    peer.read.side_effect = lambda: frames.pop() if frames else None
    peer.write.return_value = True

    async def serve(ws):
        replied = False
        async for raw in ws:
            event = json.loads(raw)
            if answered and event["type"] == "session.instructions.append":
                await ws.send(
                    json.dumps({"type": "session.output_transcript.delta", "delta": question})
                )
                await ws.send(
                    json.dumps(
                        {
                            "type": "session.output_audio.delta",
                            "delta": base64.b64encode(b"\x00\x20" * 7200).decode(),
                        }
                    )
                )
            if event["type"] == "session.input_audio.append" and not replied:
                replied = True
                await ws.send(
                    json.dumps(
                        {
                            "type": "session.input_transcript.delta",
                            "delta": "Oui.",
                        }
                    )
                )
                await wait_for(heard.is_set)
                await ws.send(
                    json.dumps({"type": "session.output_transcript.delta", "delta": thanks})
                )
                await wait_for(thanked.is_set)
                await ws.send(
                    json.dumps({"type": "session.input_transcript.delta", "delta": "Salut."})
                )
                if ending in ("agent", "hangup"):
                    await wait_for(goodbye.is_set)
                    tool = "telephony_hangup" if ending == "hangup" else "finish_phone_call"
                    args = {} if ending == "hangup" else {"availability": ["Invented quote"]}
                    await ws.send(
                        json.dumps(
                            {
                                "type": "session.delegation.created",
                                "delegation": {"id": "finish", "target": "responses"},
                            }
                        )
                    )
                    await ws.send(
                        json.dumps(
                            {
                                "type": "response.event",
                                "delegation_id": "finish",
                                "event": {
                                    "type": "response.output_item.done",
                                    "item": {
                                        "type": "function_call",
                                        "name": tool,
                                        "call_id": "end1",
                                        "arguments": json.dumps(args),
                                    },
                                },
                            }
                        )
                    )
            if event["type"] == "session.start":
                await ws.send(json.dumps({"type": "session.started", "session": {"id": "test"}}))
            if event["type"] == "session.close":
                closed_before_model.append(peer.finished)
                await ws.send(json.dumps({"type": "session.closed", "reason": "close_requested"}))
                return

    async with websockets.serve(serve, "127.0.0.1", 0) as server:

        def build(*args, **kwargs):
            provider, voice, model = original(*args, **kwargs)
            provider._base_url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            connect = provider.connect

            async def prepare(*args, **kwargs):
                await connect(*args, **kwargs)
                ready.set()

            provider.connect = prepare

            def transcribed(session, text, role, final):
                if final and role == "assistant" and text == question:
                    asked.set()
                if final and role == "user" and text == "Oui.":
                    heard.set()
                if final and role == "assistant" and text == thanks:
                    thanked.set()
                if final and role == "user" and text == "Salut.":
                    goodbye.set()

            provider.on_transcription(transcribed)
            return provider, voice, model

        monkeypatch.setattr(phone_voice, "build_realtime_provider", build)
        phone = engine._clients.phone = phone_tools.PhoneTools(engine, settings, frozenset())
        engine._dispatch_tool_call = phone.call
        ctx = ToolCallContext(room_id=phone.room, channel_id="assistant", tool_call_id="req")
        try:
            with tool_turn_context(room_id=phone.room, call=ctx):
                raw = await ToolMixin._handle_tool_call(
                    engine, "telephony_call", {"contact": "Marie", "goal": GOAL}
                )
            receipt = json.loads(raw)
            assert receipt["status"] == "accepted"
            assert receipt["owner_approved"] and receipt["outcome_pending"]
            await wait_for(lambda: ready.is_set() and peer.dial.called)
            engine._show_tool_result.assert_not_called()
            if answered:
                assert not peer.write.called
                peer.state = "answered"
                await wait_for(lambda: any(any(c.args[0]) for c in peer.write.call_args_list))
                await wait_for(asked.is_set)
                frames.extend([b"\x00\x20" * 960] * 4)
                await wait_for(goodbye.is_set)
                if ending == "recipient":
                    engine._show_tool_result.assert_not_called()
                    peer.state = "ended"
                elif ending == "hangup":
                    # No new model reply or idle event follows this explicit hangup.
                    async with asyncio.timeout(1):
                        await wait_for(lambda: peer.finished)
            else:
                peer.failure, peer.state = "lookup_failed", "failed"
            await wait_for(lambda: engine._session_kit.kit.deliver.called)
            peer.dial.assert_called_once_with(NUMBER)
            engine._show_tool_result.assert_called_once()
            row = engine._show_tool_result.call_args.args[0]
            assert row.call_id == engine.tool_started.emit.call_args.args[0].id
            report = json.loads(engine._session_kit.kit.deliver.call_args.args[1])
            assert report["owner_approved"] and not report["outcome_pending"]
            assert report["connected"] is answered
            if answered:
                assert row.status == report["status"] == "completed"
                assert report["reply"] == "Oui. … Salut."
                if ending in ("agent", "hangup"):
                    peer.close.assert_called_once()
                    assert closed_before_model == [True]
                    assert report["ended_by"] == "agent"
                    assert report["hangup_status"] == "acknowledged"
                    assert "hangup_warning" not in report
                    assert report["availability"] == []
                    assert "Invented quote" not in str(report)
                    assert "finish_phone_call refused" not in caplog.text
                assert report["transcript"] == [
                    {"speaker": "phone_agent", "text": question},
                    {"speaker": "recipient", "text": "Oui."},
                    {"speaker": "phone_agent", "text": thanks},
                    {"speaker": "recipient", "text": "Salut."},
                ]
                assert "Oui." not in row.text and question not in row.text
                engine.session_notice.emit.assert_not_called()
                status = ToolCallContext(
                    room_id=phone.room, channel_id="assistant", tool_call_id="status"
                )
                with tool_turn_context(room_id=phone.room, call=status):
                    result = await ToolMixin._handle_tool_call(
                        engine, "telephony_get_call_status", {"call_id": receipt["call_id"]}
                    )
                assert json.loads(result) == report
                assert "transcript" not in engine._show_tool_result.call_args.args[0].text
            else:
                assert not report["transcript"]
                assert row.status == report["status"] == "failed"
                assert json.loads(row.text) == {
                    "service": "whatsapp",
                    "status": "failed",
                    "connected": False,
                    "failure_reason": "lookup_failed",
                }
                engine.session_notice.emit.assert_called_once()
                assert report["failure_reason"] == "lookup_failed"
                assert "stage=dial reason=lookup_failed" in caplog.text
                assert "service=whatsapp types=RuntimeError" in caplog.text
            assert NUMBER not in caplog.text and NUMBER not in row.text
            assert peer.finished
        finally:
            await phone.close()


def test_phone_row_stays_pending_between_text_turns(qtbot):
    from roomkit_assistant.tool_events import ToolCall, ToolResult
    from roomkit_assistant.widgets.chat_view import ChatView

    chat = ChatView()
    qtbot.addWidget(chat)
    row = chat.add_tool_call(ToolCall("call", "telephony_call", "{}"))
    chat.finish_text_turn()
    assert row.result is None
    chat.finish_tool_call(ToolResult("call", "failed", '{"connected":false}'))
    assert row.result.status == "failed"
    chat.end_session()
    assert row.result.status == "failed"


@pytest.mark.parametrize("cancel", ["escape", "return", "close"])
async def test_owner_can_cancel_without_dialing_or_loading_for_a_number(
    engine, monkeypatch, qapp, qtbot, cancel
):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton

    device = Mock(label="WhatsApp · ••••2222", load_contacts=AsyncMock())
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, SETTINGS, frozenset())
    try:
        task = asyncio.create_task(
            phone.backend.dial(
                roomkit_tools.TelephonyScope("room", "assistant", "one"),
                contact=None,
                phone_number=NUMBER,
                goal=GOAL,
            )
        )
        await wait_for(lambda: qapp.activeModalWidget() is not None)
        dialog = qapp.activeModalWidget()
        button = dialog.findChild(QPushButton, "phone_destination")
        assert NUMBER in button.accessibleName() and not button.isDefault()
        if cancel == "close":
            dialog.close()
        else:
            qtbot.keyClick(dialog, Qt.Key.Key_Escape if cancel == "escape" else Qt.Key.Key_Return)
        with pytest.raises(roomkit_tools.AccessRefusedError):
            await asyncio.wait_for(task, 1)
        device.load_contacts.assert_not_called()
        device.connect.assert_not_called()
        assert not phone.endings
    finally:
        await phone.close()


@pytest.mark.parametrize("disabled", [False, True])
async def test_saved_contacts_and_manual_entry_work_without_device_contacts(
    engine, monkeypatch, qapp, disabled
):
    from PySide6.QtWidgets import QLineEdit, QPushButton

    device = Mock(label="WhatsApp · ••••2222", load_contacts=AsyncMock(side_effect=OSError))
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    off = frozenset({"whatsapp_find_contact"} if disabled else ())
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, SETTINGS, off)
    try:
        scope = roomkit_tools.TelephonyScope("room", "assistant", "one")
        task = asyncio.create_task(phone.authorize(scope, "dial", "Marie", None, GOAL))
        await wait_for(lambda: qapp.activeModalWidget() is not None)
        dialog = qapp.activeModalWidget()
        await wait_for(lambda: dialog.findChild(QPushButton, "phone_destination"))
        assert NUMBER in dialog.findChild(QPushButton, "phone_destination").accessibleName()
        search = dialog.findChild(QLineEdit, "phone_contact_search")
        search.setText("Reception")
        assert not dialog.findChildren(QPushButton, "phone_destination")
        search.setText("+1 (202) 555-0122")
        dialog.findChild(QPushButton, "phone_destination").click()
        assert await asyncio.wait_for(task, 1) == "+12025550122"
        assert device.load_contacts.await_count == (0 if disabled else 1)
        device.find_contacts.assert_not_called()
        device.connect.assert_not_called()
    finally:
        await phone.close()


async def test_cancelling_during_contact_loading_stops_the_search(engine, monkeypatch, qapp):
    loading = asyncio.Event()
    stopped = asyncio.Event()

    async def load():
        loading.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    device = Mock(label="WhatsApp · ••••2222", load_contacts=load)
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, SETTINGS, frozenset())
    try:
        task = asyncio.create_task(
            phone.backend.dial(
                roomkit_tools.TelephonyScope("room", "assistant", "one"),
                contact="Chloé",
                phone_number=None,
                goal=GOAL,
            )
        )
        await asyncio.wait_for(loading.wait(), 1)
        qapp.activeModalWidget().reject()
        with pytest.raises(roomkit_tools.AccessRefusedError):
            await asyncio.wait_for(task, 1)
        assert stopped.is_set()
        device.connect.assert_not_called()
    finally:
        await phone.close()


async def test_contact_permission_revoked_before_click(engine, monkeypatch, qapp):
    from PySide6.QtWidgets import QPushButton

    device = Mock(label="WhatsApp · ••••2222", load_contacts=AsyncMock())
    device.find_contacts.return_value = [("Chloé", NUMBER)]
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, SETTINGS, frozenset())
    try:
        task = asyncio.create_task(
            phone.backend.dial(
                roomkit_tools.TelephonyScope("room", "assistant", "one"),
                contact="Chloé",
                phone_number=None,
                goal=GOAL,
            )
        )
        await wait_for(lambda: qapp.activeModalWidget() is not None)
        dialog = qapp.activeModalWidget()
        await wait_for(lambda: dialog.findChild(QPushButton, "phone_destination"))
        save_settings({"disabled_tools": '["whatsapp_find_contact"]'})
        dialog.findChild(QPushButton, "phone_destination").click()
        with pytest.raises(roomkit_tools.AccessRefusedError):
            await asyncio.wait_for(task, 1)
        device.connect.assert_not_called()
    finally:
        await phone.close()


@pytest.mark.parametrize("selected", ["sip", "whatsapp"])
async def test_omitted_service_is_chosen_in_the_contact_row(
    engine, qapp, qtbot, monkeypatch, selected
):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton
    from roomkit.core.exceptions import ToolRefusedError

    device = Mock(label="WhatsApp · ••••2222", load_contacts=AsyncMock())
    device.find_contacts.return_value = [("Chloé", NUMBER)]
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    # Stop after routing, before starting the voice agent or any network operation.
    sip = AsyncMock(side_effect=OSError("offline test"))
    wa = AsyncMock(side_effect=OSError("offline test"))
    monkeypatch.setattr(
        phone_tools.PhoneTools, "_sip_line", lambda *_: phone_tools.PhoneLine("pbx.test:5060", sip)
    )
    monkeypatch.setattr(
        phone_tools.PhoneTools,
        "_whatsapp_line",
        lambda *_: phone_tools.PhoneLine(device.label, wa),
    )
    settings = {**SETTINGS, "phone_host": "pbx.test", "phone_contacts": "Chloé = 101"}
    phone = engine._clients.phone = phone_tools.PhoneTools(engine, settings, frozenset())

    async def dial(key, **kwargs):
        ctx = ToolCallContext(room_id=phone.room, channel_id="assistant", tool_call_id=key)
        with tool_turn_context(room_id=phone.room, call=ctx):
            return json.loads(
                await phone.call("telephony_call", {"contact": "Chloe", "goal": GOAL, **kwargs})
            )

    try:
        for service in ["other", "", ["sip"], False]:
            with pytest.raises(ToolRefusedError, match="unavailable"):
                await dial("unknown", service=service)
        task = asyncio.create_task(dial("ask"))
        await wait_for(lambda: qapp.activeModalWidget() is not None)
        dialog = qapp.activeModalWidget()
        await wait_for(lambda: dialog.findChildren(QPushButton, "phone_route"))
        buttons = {b.accessibleName(): b for b in dialog.findChildren(QPushButton, "phone_route")}
        assert set(buttons) == {
            "Call Chloé 101 via SIP",
            f"Call Chloé {NUMBER} via SIP",
            f"Call Chloé {NUMBER} via WhatsApp",
        }
        assert not dialog.findChildren(QPushButton, "phone_destination")
        sip.assert_not_called()
        wa.assert_not_called()
        label = "SIP" if selected == "sip" else "WhatsApp"
        qtbot.mouseClick(buttons[f"Call Chloé {NUMBER} via {label}"], Qt.MouseButton.LeftButton)
        receipt = await asyncio.wait_for(task, 1)
        assert receipt["service"] == selected
        await wait_for(lambda: receipt["call_id"] in phone._results)
        report = json.loads(phone._results[receipt["call_id"]])
        assert report["service"] == selected and report["status"] == "failed"
        assert sip.await_count == int(selected == "sip")
        assert wa.await_count == int(selected == "whatsapp")
        save_settings({f"phone_{selected}_enabled": False})
        with pytest.raises(ToolRefusedError, match="unavailable"):
            await dial("disabled", service=selected)
        assert not qapp.activeModalWidget()
    finally:
        await phone.close()


def test_editing_one_service_preserves_independent_switches(qapp, monkeypatch):
    device = Mock(label="WhatsApp · ••••2222")
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    page = IntegrationsPage({**load_settings(), "phone_host": "pbx.test", "phone_enabled": True})
    try:
        phone = page.communications.calls
        phone.service_toggles["phone_sip_enabled"].setChecked(False)
        page.tabs.bar.setCurrentIndex(1)
        saved = page.get_settings()
        assert saved["phone_whatsapp_enabled"] and not saved["phone_sip_enabled"]
        assert saved["phone_host"] == "pbx.test"
        page.communications.sip.button.click()
        assert phone.get_settings()["phone_sip_enabled"] is False
    finally:
        page.deleteLater()


def test_disabled_sip_offers_only_whatsapp_tools(engine, monkeypatch):
    device = Mock(label="WhatsApp · ••••2222")
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    settings = {**SETTINGS, "phone_host": "pbx.test", "phone_sip_enabled": False}
    tools = phone_tools.PhoneTools(engine, settings, frozenset())
    assert list(tools.lines) == ["whatsapp"]
    assert "telephony_send_dtmf" not in tools.tools
    assert "telephony_blind_transfer" not in tools.tools
