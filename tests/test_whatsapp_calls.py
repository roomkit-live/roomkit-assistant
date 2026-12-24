"""Synthetic callers and providers. No WhatsApp connection, API key or microphone."""

import asyncio
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import test_whatsapp_memory
from roomkit.providers.ai import MockAIProvider
from roomkit.voice.realtime import MockRealtimeProvider
from roomkit.voice.stt.mock import MockSTTProvider
from roomkit.voice.tts.mock import MockTTSProvider
from test_whatsapp_access import LID, MATCHA, OTHER, OWNER, message
from test_whatsapp_accounts import open_page
from test_whatsapp_chat import until
from test_whatsapp_groups import jpeg

from roomkit_assistant import phone_voice, whatsapp_calls, whatsapp_memory, whatsapp_welcome
from roomkit_assistant import whatsapp_access as access
from roomkit_assistant.settings import save_settings
from roomkit_assistant.whatsapp_accounts import Slot

setup = test_whatsapp_memory.setup
PCM = b"\x00\x18" * 960


@pytest.mark.parametrize("slot", list(Slot))
def test_independent_opt_in_and_old_builds(qtbot, setup, monkeypatch, slot):
    setup.configure(slot)
    monkeypatch.setattr(whatsapp_calls, "backend", lambda: Mock)
    page = open_page(qtbot)
    panel = page.communications
    panel.reveal_search_target("communications.access.private_chat.toggle")
    ui = panel.access.private_chat
    assert not ui.incoming_calls.isChecked()
    assert not ui.call_text.isEnabled()
    ui.incoming_calls.click()
    assert ui.call_text.isEnabled() and ui.call_text.currentData() == "useful"
    ui.call_text.setCurrentIndex(ui.call_text.findData("requested"))
    save_settings(panel.get_settings())
    chat = access.OwnerChat.read(slot.read(access.OWNER_CHAT), setup.role)
    assert chat.incoming_calls and not chat.voice_notes and chat.reply_mode == "text"
    assert chat.call_text == "requested"
    assert slot.other.read(access.OWNER_CHAT) == "{}"
    assert "Appelle-moi" in whatsapp_welcome.introduction(
        {"stt_language": "fr"}, chat, media=False
    )
    ui.reset()
    assert not ui.incoming_calls.isChecked()
    setup.configure(slot)
    monkeypatch.setattr(whatsapp_calls, "backend", lambda: None)
    old_page = open_page(qtbot)
    old = old_page.communications
    old.reveal_search_target("communications.access.private_chat.toggle")
    assert not old.access.private_chat.incoming_calls.isEnabled()


class Peer:
    def __init__(self):
        self.state = "answered"
        self.finished = False
        self.received = []
        self.audio = deque()

    def read(self):
        return self.audio.popleft() if self.audio else None

    def write(self, pcm):
        if any(pcm):
            self.received.append(pcm)
        return True

    def close(self):
        self.finished = True


@pytest.fixture
async def live(setup, monkeypatch):
    if not whatsapp_calls.backend():
        pytest.skip("WhatsApp provider with incoming audio required")
    save_settings({"conversation_mode": "realtime", "provider": "openai", "phone_enabled": False})
    setup.offers = deque()
    setup.provider = MockRealtimeProvider()
    setup.voice = Mock(return_value=(setup.provider, "voice", "model"))
    monkeypatch.setattr(phone_voice, "build_realtime_provider", setup.voice)
    setup.peer = Peer()
    setup.text = setup.bot._text = Mock(account=MATCHA)
    setup.bot._linked_account = lambda: MATCHA
    setup.text.read_call.side_effect = lambda: setup.offers.popleft() if setup.offers else None
    setup.text.answer_call.return_value = setup.peer
    try:
        yield setup
    finally:
        await setup.service.stop()


async def test_default_off_and_missing_provider_leave_text_working(live, monkeypatch):
    live.configure()
    live.service.start()
    await until(lambda: live.service.listening_to_owner)
    await asyncio.sleep(0.2)
    live.text.read_call.assert_not_called()
    monkeypatch.setattr(whatsapp_calls, "backend", lambda: None)
    live.configure(incoming_calls=True)
    live.service.apply()
    await until(lambda: live.service.status == whatsapp_calls.UPDATE)
    await live.bot.source.receive(message("Salut"))
    live.bot.source.send_text.assert_awaited_once()


async def test_listener_failure_shows_retry_then_recovers_without_disclosing_details(
    live, monkeypatch, caplog
):
    backend = whatsapp_calls.backend()
    attempts = Mock(side_effect=[RuntimeError(f"provider detail {OWNER}"), backend(live.bot)])
    monkeypatch.setattr(whatsapp_calls, "backend", lambda: attempts)
    live.configure(incoming_calls=True)
    live.service.start()
    await until(lambda: live.service.status == whatsapp_calls.LISTENER_FAILED)
    live.text.read_call.assert_not_called()
    await until(lambda: "Listening for private messages and calls" in live.service.status)
    assert live.text.read_call.called
    assert "failed stage=listener" in caplog.text and OWNER not in caplog.text


async def test_lid_only_owner_never_authorizes_an_unverified_phone(live, caplog):
    caplog.set_level("INFO", logger="roomkit_assistant")
    live.configure(incoming_calls=True)
    owner = access.Owner.from_sender(access.Sender("", LID))
    role = live.role.model_copy(update={"owner": owner})
    chat = access.OwnerChat(grant=role.chat_grant, name="Matcha", incoming_calls=True)
    save_settings(
        {access.SETTING: role.model_dump_json(), access.OWNER_CHAT: chat.model_dump_json()}
    )
    live.offers.extend([(1, OWNER), (2, "8888@lid"), (3, LID)])
    live.service.start()
    await until(lambda: live.service.on_call)
    live.text.answer_call.assert_called_once_with(3)
    assert "ignored=unverified_address_type address=phone" in caplog.text
    assert "ignored=not_owner address=lid" in caplog.text
    assert "WhatsApp inbound audio connected" in caplog.text
    assert all(value not in caplog.text for value in (LID, "8888@lid", OWNER))


async def test_fish_memory_keeps_a_late_question_with_its_own_reply(live):
    live.configure(incoming_calls=True, remember=True)
    save_settings({"provider": "fish_audio"})
    live.service.start()
    await until(lambda: live.service.listening_to_owner)
    live.offers.append((1, OWNER))
    provider = live.provider
    await until(lambda: provider.injected_texts)
    session = next(iter(provider._sessions.values()))
    await provider.simulate_transcription(session, "Hello!")
    call = live.service._session.call
    await until(lambda: call._turns)
    for index, (question, answer) in enumerate([("Where?", "Québec."), ("When?", "Friday.")]):
        await provider.simulate_speech_start(session)
        await provider.simulate_speech_end(session)
        await provider.simulate_transcription(session, answer)
        await provider.simulate_transcription(session, question, "user")
        await until(lambda expected=(index + 1) * 2: len(call.exchanges()) == expected)
    live.service.hangup()
    await until(lambda: live.service._session.call is None)
    await live.bot.source.receive(message("And then?", mid="after"))
    assert [m.content for m in live.model.calls[-1].messages] == [
        "[WhatsApp voice call] Where?",
        "Québec.",
        "[WhatsApp voice call] When?",
        "Friday.",
        "And then?",
    ]


async def test_duplex_starts_with_greeting_in_prompt_and_accepts_audio(live):
    model = "gemini-live-duplex-1"
    live.configure(incoming_calls=True)
    save_settings({"provider": "gemini", "model": model})
    provider = MockRealtimeProvider(model=model, full_duplex=True)
    live.voice.return_value = (provider, "Aoede", model)
    live.service.start()
    await until(lambda: live.service.listening_to_owner)
    live.offers.append((1, OWNER))
    await until(lambda: provider._sessions)
    live.peer.audio.append(PCM)
    await until(lambda: provider.sent_audio)
    request = next(call.args for call in provider.calls if call.method == "connect")
    assert "Greet them briefly" in request["system_prompt"]
    assert request["input_sample_rate"] == 16000 and request["output_sample_rate"] == 24000
    assert not provider.injected_texts
    live.service.hangup()
    await until(lambda: live.peer.finished)


@pytest.mark.parametrize(("caller", "slot"), [(OWNER, Slot.PRIMARY), (LID, Slot.SECOND)])
async def test_real_voice_bridge_owner_only_and_follow_up_after_hangup(live, caller, slot):
    live.configure(slot, incoming_calls=True, photos=True, remember=True)
    live.service.start()
    service = live.service.for_slot(slot)
    await until(lambda: service.listening_to_owner)
    source = live.bot.source
    source.download_private_media.return_value = jpeg()
    await source.receive(message("My rabbit", private_media="photo"))
    live.offers.extend([(1, OTHER), (2, "+1 2025550123"), (3, "123@g.us"), (4, caller)])
    provider = live.provider
    await until(lambda: provider.injected_texts)
    assert service.on_call
    live.text.answer_call.assert_called_once_with(4)
    live.voice.assert_called_once()
    session = next(iter(provider._sessions.values()))
    request = next(c.args for c in provider.calls if c.method == "connect")
    prompt = request["system_prompt"]
    assert "Matcha" in prompt and "My rabbit" in prompt and "Private answer" in prompt
    assert "data:image" not in prompt and OWNER not in prompt and LID not in prompt
    assert [tool["name"] for tool in request["tools"]] == ["send_whatsapp_text"]
    assert session.metadata["transport_sample_rate"] == 16000
    live.peer.audio.append(PCM)
    await until(lambda: provider.sent_audio)
    await provider.simulate_audio(session, PCM * 2)
    await until(lambda: live.peer.received)
    await provider.simulate_transcription(session, "Salut !")
    await provider.simulate_transcription(session, "Draft", "user", is_final=False)
    await provider.simulate_transcription(session, "Her name is Cléo", "user")
    await provider.simulate_transcription(session, "I will remember Cléo.")
    await asyncio.sleep(0.1)
    if caller == OWNER:
        live.peer.state = "ended"
    else:
        service.hangup()
    await until(lambda: service._session.call is None)
    assert live.peer.finished and service.connected
    assert not service._session.call_problem and not service.memory_problem
    assert source.send_text.await_count == 1
    assert b"Her name is" not in whatsapp_memory._path(slot).read_bytes()
    await live.service.stop()
    live.service.start()
    await until(lambda: service.listening_to_owner)
    await live.bot.source.receive(message("What is her name?", mid="again"))
    previous = [m.content for m in live.model.calls[-1].messages]
    assert previous[2:] == [
        "[WhatsApp voice call] Her name is Cléo",
        "I will remember Cléo.",
        "What is her name?",
    ]


@pytest.mark.parametrize("change", ["disable", "clear", "link", "stop"])
async def test_revocation_or_erasure_ends_call_without_restoring_history(live, change):
    live.configure(incoming_calls=True, remember=True)
    service = live.service
    service.start()
    live.offers.append((1, OWNER))
    await until(lambda: live.provider.injected_texts)
    session = next(iter(live.provider._sessions.values()))
    await live.provider.simulate_transcription(session, "Private question", "user")
    await live.provider.simulate_transcription(session, "Private answer")
    if change == "disable":
        live.configure(incoming_calls=False, remember=True)
        service.apply()
    elif change == "clear":
        assert service.clear_memory()
    elif change == "link":
        live.bot.account = "15550005555"
    else:
        await service.stop()
    await until(lambda: live.peer.finished and not service.on_call)
    assert not whatsapp_memory._path(Slot.PRIMARY).exists()


async def test_pipeline_uses_isolated_clients_and_voice_playback(live, monkeypatch):
    from roomkit.providers.ai import AIResponse, AIToolCall
    from roomkit.voice.pipeline.vad import VADEvent, VADEventType
    from roomkit.voice.pipeline.vad.mock import MockVADProvider

    vad = MockVADProvider(
        [
            VADEvent(type=VADEventType.SPEECH_START),
            None,
            None,
            VADEvent(type=VADEventType.SPEECH_END, audio_bytes=PCM * 8),
        ]
    )
    live.configure(incoming_calls=True, call_text="requested")
    save_settings({"conversation_mode": "voice_channel"})
    engine = SimpleNamespace(
        _build_stt=AsyncMock(return_value=(MockSTTProvider(["Envoie-moi le nom."]), "test")),
        _build_tts=AsyncMock(return_value=(MockTTSProvider(), 16000)),
        _build_vc_vad=Mock(return_value=vad),
        loading_status=Mock(),
    )
    message = AIToolCall(id="sms", name="send_whatsapp_text", arguments={"text": "Le Saint-Amour"})
    llm = MockAIProvider(
        ai_responses=[
            AIResponse(content="Bonjour, je suis Matcha."),
            AIResponse(content="", tool_calls=[message]),
            AIResponse(content="C’est envoyé."),
        ]
    )
    monkeypatch.setattr(phone_voice, "create_ai_provider", Mock(return_value=llm))
    live.service.start(engine)
    live.offers.append((5, LID))
    await until(lambda: llm.calls)
    assert "Matcha" in llm.calls[0].system_prompt
    assert {tool.name for tool in llm.calls[0].tools} - {"read_stored_result"} == {
        "send_whatsapp_text"
    }
    await until(lambda: live.peer.received)
    live.bot.source.send_text.assert_not_awaited()
    live.peer.audio.extend([PCM] * 6)
    await until(lambda: len(llm.calls) == 3)
    live.bot.source.send_text.assert_awaited_once_with(LID, "Le Saint-Amour")
    assert engine._build_stt.await_args.kwargs["fresh"]
    assert engine._build_tts.await_args.kwargs["fresh"]
    live.voice.assert_not_called()
    live.text.answer_call.assert_called_once_with(5)
    live.service.hangup()
    await until(lambda: live.peer.finished)


async def test_revoked_during_preparation_never_picks_up(live):
    live.configure(incoming_calls=True)
    save_settings({"conversation_mode": "voice_channel"})
    loading = asyncio.Event()

    async def prepare(*args, **kwargs):
        loading.set()
        await asyncio.Event().wait()

    live.service.start(SimpleNamespace(_build_stt=prepare))
    live.offers.append((42, LID))
    await asyncio.wait_for(loading.wait(), timeout=3)
    live.service.clear_memory()
    await until(lambda: live.service._session.call is None)
    live.text.answer_call.assert_not_called()


async def test_hangup_during_greeting_releases_line_for_next_call(live, monkeypatch):
    greeting = asyncio.Event()

    async def blocked(*args, **kwargs):
        greeting.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(live.provider, "inject_text", blocked)
    live.configure(incoming_calls=True)
    live.service.start()
    live.offers.append((1, LID))
    await asyncio.wait_for(greeting.wait(), timeout=4)
    live.service.hangup()
    await until(lambda: live.peer.finished and not live.service.on_call)
    assert live.service.connected and not live.service._session.call_problem
    live.provider = MockRealtimeProvider()
    live.voice.return_value = (live.provider, "voice", "model")
    live.text.answer_call.return_value = Peer()
    live.offers.append((2, OWNER))
    await until(lambda: live.provider.injected_texts)
    assert live.text.answer_call.call_count == 2


async def test_queued_owner_turn_is_forgotten_with_the_call(live):
    live.configure(incoming_calls=True, remember=True)
    live.service.start()
    live.offers.append((1, LID))
    await until(lambda: live.provider.injected_texts)
    source = live.bot.source
    await source.receive(message("A queued message"))
    await asyncio.sleep(0)
    assert live.service.clear_memory()
    await until(lambda: live.peer.finished and not live.service.on_call)
    await live.service._session.notes.task
    source.send_text.assert_not_awaited()
    assert not live.model.calls
    assert not whatsapp_memory._path(Slot.PRIMARY).exists()


@pytest.mark.parametrize("requests", [False, True])
async def test_calls_do_not_require_a_text_model_or_guest_requests(live, monkeypatch, requests):
    from roomkit_assistant import whatsapp_chat, whatsapp_guests

    live.configure(incoming_calls=True)
    monkeypatch.setattr(whatsapp_chat, "text_chat_unavailable", lambda _: "No text model")
    guests = whatsapp_guests.Guests(grant=live.role.guest_grant, requests=requests)
    save_settings({whatsapp_guests.SETTING: guests.model_dump_json()})
    live.offers.append((1, OWNER))
    live.service.start()
    await until(lambda: live.provider.injected_texts)
    live.text.answer_call.assert_called_once_with(1)
    assert "call with the verified owner" in live.service.status


@pytest.mark.parametrize("in_time", [True, False])
async def test_a_call_during_a_written_reply_waits_for_it(live, monkeypatch, in_time):
    from roomkit_assistant import whatsapp_incoming

    monkeypatch.setattr(whatsapp_incoming, "_REPLY_WAIT_SECONDS", 5 if in_time else 0.2)
    live.configure(incoming_calls=True)
    live.service.start()
    await until(lambda: live.service._session and live.service._session.calls_ready)
    session = live.service._session
    async with session.owner_lock:  # held while the model writes
        live.offers.append((1, LID))
        await until(lambda: not live.offers)
        await asyncio.sleep(0.4)
        live.text.answer_call.assert_not_called()
        assert (session.call_problem == whatsapp_calls.MISSED) is not in_time
    if in_time:
        await until(lambda: live.service.on_call)
        live.text.answer_call.assert_called_once_with(1)
        live.service.hangup()
        await until(lambda: live.peer.finished)
    else:
        # The listener is back for the next call, and the lock is free.
        await until(lambda: session.calls_ready and not session.owner_lock.locked())
        assert whatsapp_calls.MISSED in live.service.status


async def test_elevenlabs_never_answers_a_guest(live):
    from test_whatsapp_guests import FIRST, A

    from roomkit_assistant import whatsapp_guests as guests

    live.configure(incoming_calls=True)
    allowed = guests.GuestPermissions(guest=FIRST, incoming_calls=True)
    policy = guests.Guests(grant=live.role.guest_grant, approved=(FIRST,), permissions=(allowed,))
    save_settings({guests.SETTING: policy.model_dump_json(), "provider": "elevenlabs"})
    live.service.start()
    await until(lambda: live.service._session and live.service._session.calls_ready)
    live.offers.append((1, A.lid))
    await until(lambda: live.service._session.call_problem == whatsapp_calls.GUEST_VOICE)
    live.voice.assert_not_called()
    live.text.answer_call.assert_not_called()
    # The owner may still talk to the agent they set up.
    live.offers.append((2, LID))
    await until(lambda: live.service.on_call)
    live.text.answer_call.assert_called_once_with(2)
    assert whatsapp_calls.guest_problem({"provider": "elevenlabs"})
    voice = {"provider": "elevenlabs", "conversation_mode": "voice_channel"}
    assert not whatsapp_calls.guest_problem(voice)
