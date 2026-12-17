"""No device, microphone, model, keyring, downloads or network required."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
import test_whatsapp_memory
from roomkit.models import ProviderResult
from roomkit.providers.ai import AIResponse
from roomkit.voice import AudioChunk
from test_whatsapp_access import LID, MATCHA, OTHER, OWNER, message, verified
from test_whatsapp_accounts import open_page
from test_whatsapp_chat import action, interactions, until
from test_whatsapp_groups import jpeg
from test_whatsapp_memory import Source, restart
from test_whatsapp_owner_chat import opt_in

from roomkit_assistant import whatsapp_access as access
from roomkit_assistant import whatsapp_chat as chat
from roomkit_assistant import whatsapp_guests, whatsapp_media
from roomkit_assistant import whatsapp_voice as voice
from roomkit_assistant.settings import save_settings
from roomkit_assistant.whatsapp_accounts import Slot

setup = test_whatsapp_memory.setup
PCM = b"\x12\x01" * 2400


class VoiceSource(Source):
    def __init__(self, device, *, private_media=False, **kwargs):
        super().__init__(device, private_media=private_media, **kwargs)
        self.send_typing.return_value = "sent"
        self.send_recording = AsyncMock(return_value="sent")
        self.send_voice_note = AsyncMock(
            return_value=ProviderResult(success=True, provider_message_id="out-voice")
        )
        self.react_to_private = AsyncMock(return_value=ProviderResult(success=True))


@pytest.fixture
async def scenario(setup, monkeypatch):
    async def stream(text):
        yield AudioChunk(data=PCM[:2400], sample_rate=24000)
        yield AudioChunk(data=PCM[2400:], sample_rate=24000, is_final=True)

    monkeypatch.setattr(chat, "source_type", lambda: VoiceSource)
    setup.tts = SimpleNamespace(synthesize_stream=Mock(side_effect=stream), close=AsyncMock())
    setup.factory = Mock(return_value=(setup.tts, 24000))
    setup.stt = SimpleNamespace(
        transcribe=AsyncMock(return_value=SimpleNamespace(text="Quel animal ?")), close=AsyncMock()
    )
    monkeypatch.setattr(whatsapp_media, "_recognizer", lambda _: setup.stt)
    monkeypatch.setattr(voice, "create_tts_provider", setup.factory)
    monkeypatch.setattr(voice, "prepare_tts", AsyncMock())
    save_settings({"vc_tts_provider": "pocket", "vc_pocket_voice": "chosen"})

    async def start(mode="adaptive", **options):
        setup.configure(reply_mode=mode, voice_notes=True, photos=True, **options)
        setup.service.start()
        await until(lambda: setup.service.listening_to_owner)
        source = setup.bot.source
        source.download_private_media.return_value = PCM
        return source

    setup.start = start
    try:
        yield setup
    finally:
        await setup.service.stop()


@pytest.mark.parametrize("slot", list(Slot))
def test_reply_mode_is_per_slot_and_old_providers_keep_text(qtbot, setup, monkeypatch, slot):
    setup.configure(slot)
    monkeypatch.setattr(chat, "source_type", lambda: VoiceSource)
    page = open_page(qtbot)
    comm = page.communications
    comm.reveal_search_target("communications.access.private_chat.toggle")
    ui = comm.access.private_chat
    assert ui.reply_mode.currentData() == "text"
    assert ui.reply_mode.count() == 4
    ui.reply_mode.setCurrentIndex(ui.reply_mode.findData("adaptive"))
    assert "Enable Voice notes" in ui.voice_hint.text()
    ui.voice_notes.click()
    assert "/voice" in ui.voice_hint.text()
    save_settings(comm.get_settings())
    assert access.OwnerChat.read(slot.read(access.OWNER_CHAT), setup.role).reply_mode == "adaptive"
    assert slot.other.read(access.OWNER_CHAT) == "{}"
    monkeypatch.setattr(chat, "source_type", lambda: Source)
    reopened = open_page(qtbot)
    panel = reopened.communications
    panel.reveal_search_target("communications.access.private_chat.toggle")
    control = panel.access.private_chat.reply_mode
    assert control.currentData() == "adaptive" and not control.model().item(1).isEnabled()
    assert control.model().item(0).isEnabled()


@pytest.mark.parametrize(
    ("mode", "incoming", "spoken", "written"),
    [
        ("text", "voice", False, True),
        ("adaptive", "text", False, True),
        ("adaptive", "photo", False, True),
        ("adaptive", "voice", True, False),
        ("voice", "text", True, False),
        ("voice", "photo", True, False),
        ("both", "voice", True, True),
        ("both", "text", True, True),
    ],
)
async def test_delivery_modes_and_recording_order(scenario, mode, incoming, spoken, written):
    source = await scenario.start(mode)
    order = Mock()
    for method in ("send_typing", "send_recording", "send_voice_note", "send_text"):
        order.attach_mock(getattr(source, method), method)
    if incoming == "photo":
        source.download_private_media.return_value = jpeg()
    await source.receive(message("Unknown", sender=OTHER, raw="876543@lid"))
    assert not order.mock_calls and not scenario.model.calls
    fields = {"private_media": incoming} if incoming != "text" else {}
    await source.receive(
        message("" if incoming == "voice" else "Quel animal ?", sender=LID, **fields)
    )
    assert len(scenario.model.calls) == 1
    assert scenario.factory.called == spoken
    calls = [call.send_typing(LID, is_typing=True)]
    if spoken:
        assert scenario.factory.call_args.args[1]["vc_pocket_voice"] == "chosen"
        scenario.tts.synthesize_stream.assert_called_once_with("Private answer")
        calls.extend(
            [
                call.send_recording(LID, is_recording=True),
                call.send_recording(LID, is_recording=False),
                call.send_voice_note(LID, PCM, sample_rate=24000),
            ]
        )
    else:
        calls.append(call.send_typing(LID, is_typing=False))
    if written:
        calls.append(call.send_text(LID, "Private answer"))
    assert order.mock_calls == calls
    assert len(scenario.service._session.history) == 2
    assert scenario.service._session.history[-1].content == "Private answer"


async def test_adaptive_shared_context_and_overrides_survive_restart(scenario):
    source = await scenario.start(remember=True)
    source.download_private_media.side_effect = [jpeg(), PCM]
    await source.receive(message("La lapine", private_media="photo"))
    await source.receive(message("", private_media="voice", mid="v"))
    await source.receive(message("/voice Et ensuite ?", mid="t"))
    assert source.send_text.await_count == 1 and source.send_voice_note.await_count == 2
    assert scenario.factory.call_count == 1
    await restart(scenario.service)
    scenario.tts.close.assert_awaited_once()
    source = scenario.bot.source
    await source.receive(message("Tu te souviens ?", mid="again"))
    context = scenario.model.calls[-1].messages
    assert context[0].content[1].url.startswith("data:image/")
    assert [m.content for m in context[2:]] == [
        "Quel animal ?",
        "Private answer",
        "Et ensuite ?",
        "Private answer",
        "Tu te souviens ?",
    ]
    source.send_text.assert_awaited_once()
    source.send_voice_note.assert_not_awaited()


@pytest.mark.parametrize(
    ("mode", "question", "incoming", "expected"),
    [
        ("adaptive", "Réponds-moi en vocal, comment ça va ?", False, "voice"),
        ("adaptive", "Peux-tu me répondre en vocal pour la suite ?", False, "voice"),
        ("adaptive", "Assistant, réponds en vocal.", False, "voice"),
        ("adaptive", "Could you reply with a voice note?", False, "voice"),
        ("adaptive", "Tu es là ? Réponds en audio.", False, "voice"),
        ("adaptive", "Réponds par écrit, merci", True, "text"),
        ("adaptive", "Peux-tu traduire « réponds en vocal » ?", False, "text"),
        ("voice", "/texte un lien", False, "text"),
        ("both", "Please reply in text.", True, "text"),
        ("both", "Answer by voice please", False, "voice"),
        ("text", "/voice message", False, "text"),
    ],
)
def test_single_turn_requests(mode, question, incoming, expected):
    profile = access.OwnerChat(grant="a" * 64, reply_mode=mode)
    assert voice.request(profile, question, voice=incoming)[0] == expected


async def test_cloud_speech_sees_only_prose_and_exact_details_stay_in_text(scenario):
    save_settings({"vc_tts_provider": "elevenlabs"})
    source = await scenario.start("voice", typing=False)
    body = "Lis [le guide](https://example.org/info).\n`x = 3`\n+1 234 567 8901\nme@example.org"
    scenario.model.generate = AsyncMock(return_value=AIResponse(content=body))
    await source.receive(message("Un lien ?"))
    spoken = scenario.tts.synthesize_stream.call_args.args[0]
    assert "le guide" in spoken
    assert all(s not in spoken for s in ("https", "example", "567", "x = 3"))
    source.send_text.assert_awaited_once_with(OWNER, body)
    source.send_voice_note.assert_awaited_once()
    source.send_recording.assert_not_awaited()
    source.send_typing.assert_not_awaited()
    scenario.tts.close.assert_awaited_once()


async def test_spoken_choice_still_accepts_only_the_written_card(scenario):
    source = await scenario.start("voice")
    interactions(source)
    scenario.model.generate = AsyncMock(
        side_effect=[
            action("whatsapp_ask_choice", question="Thé ?", choices=["Oui", "Non"]),
            AIResponse(content="D'accord"),
        ]
    )
    await source.receive(message("Question"))
    source.send_voice_note.assert_awaited_once()
    assert scenario.service._session.pending[0] == "card"
    for card in ("out-voice", "card"):
        await source.receive(
            message("Oui", mid=card + "-in", button_message_id=card, callback_data="0")
        )
    assert scenario.model.generate.await_count == 2
    assert len(scenario.service._session.history) == 4


@pytest.mark.parametrize(
    "issue", ["empty", "encoded", "odd", "long", "exception", "upload", "old"]
)
async def test_unavailable_voice_falls_back_to_text_once(scenario, issue):
    source = await scenario.start("voice")

    async def invalid(text):
        if issue == "exception":
            raise RuntimeError("private speech goes here")
        if issue != "empty":
            yield AudioChunk(
                data=b"x" if issue == "odd" else PCM,
                sample_rate=24000,
                format="mp3" if issue == "encoded" else "pcm",
            )

    if issue == "upload":
        source.send_voice_note.return_value = ProviderResult(
            success=False, error="whatsapp_upload_failed"
        )
    elif issue == "old":
        source.send_voice_note = None
    elif issue == "long":
        scenario.model.generate = AsyncMock(return_value=AIResponse(content="a" * 2000))
    else:
        scenario.tts.synthesize_stream.side_effect = invalid
    await source.receive(message("Hi"))
    source.send_text.assert_awaited_once()
    assert voice.FALLBACK in scenario.service.status
    assert len(scenario.service._session.history) == 2
    if issue not in ("old", "upload"):
        source.send_voice_note.assert_not_awaited()


async def test_approved_guest_never_uses_the_owners_voice(scenario, monkeypatch):
    monkeypatch.setattr(whatsapp_guests, "text_chat_unavailable", lambda _: "")
    sender = access.Sender(OTHER, "876543@lid")
    guest = access.Identity.from_sender(sender)
    policy = whatsapp_guests.Guests(grant=scenario.role.guest_grant, approved=(guest,))
    save_settings({whatsapp_guests.SETTING: policy.model_dump_json()})
    source = await scenario.start("both")
    await source.receive(message("/voice Talk", sender=OTHER, raw=sender.lid))
    await scenario.service._session.guests.inboxes[guest].task
    scenario.factory.assert_not_called()
    source.send_voice_note.assert_not_awaited()
    source.send_recording.assert_not_awaited()
    source.send_text.assert_awaited_once_with(OTHER, "Private answer")
    assert not scenario.service._session.history


async def test_live_source_uses_verified_destination_for_recording_and_audio(
    tmp_path, monkeypatch
):
    storage = pytest.importorskip("roomkit_providers.whatsapp.personal.device")
    if not voice.supported(chat.source_type()):
        pytest.skip("New WhatsApp source required")
    monkeypatch.setattr("roomkit_assistant.paths.data_dir", lambda: tmp_path)
    directory = tmp_path / Slot.PRIMARY.value
    directory.mkdir()
    (directory / "account").write_text(MATCHA)
    (directory / "device.db").touch()
    role = verified(Slot.PRIMARY.device())
    save_settings(
        {
            "whatsapp_enabled": True,
            access.SETTING: role.model_dump_json(),
            access.OWNER_CHAT: opt_in(role, reply_mode="adaptive"),
            "vc_tts_provider": "pocket",
        }
    )

    async def stream(text):
        yield AudioChunk(data=PCM, sample_rate=24000)

    tts = SimpleNamespace(synthesize_stream=stream, close=AsyncMock())
    monkeypatch.setattr(voice, "create_tts_provider", lambda *_: (tts, 24000))
    monkeypatch.setattr(chat, "text_chat_unavailable", lambda _: "")
    monkeypatch.setattr(chat, "_answer", AsyncMock(return_value="Salut !"))
    incoming = SimpleNamespace(
        sender_id=OWNER,
        raw_jid=LID,
        chat_jid=LID,
        message_id="in",
        is_group=False,
        is_from_me=False,
        is_offline=False,
        timestamp=123,
        group_jid="",
        poll_id=None,
        button_reply=None,
        body="/voice Bonjour",
        media_kind=None,
        push_name="Owner",
    )
    peer = Mock(state="ready", finished=True, account=MATCHA)
    inbox = iter([incoming])
    peer.read_text.side_effect = lambda: next(inbox, None)
    for method in (peer.send_typing, peer.send_recording):
        method.return_value.poll.return_value = ("sent", None)
        method.return_value.typing_route = "lid"
    peer.send_voice_note.return_value.poll.return_value = ("acknowledged", "sent")
    monkeypatch.setattr(storage, "Session", Mock(return_value=peer))
    service = chat.WhatsAppChat()
    service.start()
    try:
        await until(lambda: service.listening_to_owner and service._session.history)
        assert peer.send_recording.call_args_list == [call(OWNER, True), call(OWNER, False)]
        peer.send_voice_note.assert_called_once_with(OWNER, PCM, 24000)
        peer.send_text.assert_not_called()
        assert [m.content for m in service._session.history] == ["Bonjour", "Salut !"]
    finally:
        await service.stop()
    tts.close.assert_awaited_once()


async def test_unknown_voice_ack_never_resends_or_enters_memory(scenario):
    source = await scenario.start("voice")
    source.send_voice_note.return_value = ProviderResult(
        success=False, error="whatsapp_unconfirmed"
    )
    await source.receive(message("Hi"))
    source.send_voice_note.assert_awaited_once()
    source.send_text.assert_not_awaited()
    assert not scenario.service._session.history
    assert "unconfirmed" in scenario.service.status


async def test_partial_delivery_remembers_only_the_spoken_part(scenario):
    source = await scenario.start("both")
    source.send_text.side_effect = RuntimeError("private text")
    scenario.model.generate = AsyncMock(
        return_value=AIResponse(content="Voici. https://example.org")
    )
    await source.receive(message("Hi"))
    assert scenario.service._session.history[-1].content == "Voici."
    assert "Written reply unconfirmed" in scenario.service.status


@pytest.mark.parametrize("stage", ["synthesize", "between", "clear"])
async def test_revoke_or_clear_blocks_pending_delivery(scenario, stage):
    source = await scenario.start("both")

    async def during_synthesis(text):
        await asyncio.sleep(0)
        if stage == "synthesize":
            save_settings({access.OWNER_CHAT: "{}"})
        if stage == "clear":
            scenario.service.clear_memory()
        yield AudioChunk(data=PCM, sample_rate=24000)

    async def after_audio(*args, **kwargs):
        save_settings({access.OWNER_CHAT: "{}"})
        return ProviderResult(success=True, provider_message_id="out")

    scenario.tts.synthesize_stream.side_effect = during_synthesis
    source.send_voice_note.side_effect = after_audio
    await source.receive(message("Hi"))
    assert source.send_voice_note.await_count == int(stage == "between")
    source.send_text.assert_not_awaited()
    assert not scenario.service._session.history
