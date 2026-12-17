"""Fish sends a separate, potentially late transcription of microphone speech."""

import asyncio
from unittest.mock import Mock

from roomkit import RealtimeVoiceChannel, RoomKit
from roomkit.voice.realtime import MockRealtimeProvider, MockRealtimeTransport

from roomkit_assistant import phone_voice
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.hooks import register_realtime_hooks
from roomkit_assistant.native_realtime import FISH_MODEL
from roomkit_assistant.widgets.main_window import MainWindow


async def test_late_fish_questions_keep_their_place_live_and_after_reopening(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    engine, chat = window._engine, window._chat
    settings = {"provider": "fish_audio"}
    thread, _ = window._history.prepare(settings)
    engine._session_settings = settings
    engine._state = EngineState.ACTIVE
    engine.state_changed.emit(EngineState.ACTIVE)
    provider = MockRealtimeProvider(model=FISH_MODEL)
    engine._register_callbacks(provider, transport=None)

    def entries():
        return [(e["role"], e["text"]) for e in chat.snapshot()]

    async def wait_for(expected):
        async with asyncio.timeout(3):
            while entries() != expected:
                await asyncio.sleep(0.01)

    async with RoomKit() as kit:
        channel = RealtimeVoiceChannel(
            "voice", provider=provider, transport=MockRealtimeTransport()
        )
        kit.register_channel(channel)
        room = await kit.create_room()
        await kit.attach_channel(room.id, "voice")
        register_realtime_hooks(kit, engine)
        session = engine._session = await channel.start_session(room.id, "local", None)
        await provider.simulate_speech_start(session)
        await provider.simulate_speech_end(session)
        assert not entries()
        await provider.simulate_transcription(session, "Très bien", is_final=False)
        await wait_for([("assistant", "Très bien")])
        await provider.simulate_transcription(session, "Salut, ça va ?", "user")
        await provider.simulate_transcription(session, "Très bien !")
        first = [("user", "Salut, ça va ?"), ("assistant", "Très bien !")]
        await wait_for(first)
        await provider.simulate_speech_start(session)
        await provider.simulate_speech_end(session)
        await provider.simulate_transcription(session, "Que veux-tu tester ?")
        await wait_for([*first, ("assistant", "Que veux-tu tester ?")])
        window._history.save()
        await provider.simulate_transcription(session, "Je fais des tests.", "user")
        expected = [*first, ("user", "Je fais des tests."), ("assistant", "Que veux-tu tester ?")]
        await wait_for(expected)
        await provider.simulate_speech_start(session)
        await channel.end_session(session)
    engine._session = None
    engine._state = EngineState.IDLE
    engine.state_changed.emit(EngineState.IDLE)
    assert entries() == expected
    reopened = MainWindow()
    qtbot.addWidget(reopened)
    reopened._history.select(thread)
    assert [(e["role"], e["text"]) for e in reopened._chat.snapshot()] == expected


async def test_outgoing_call_preserves_the_recipient_quote_and_question_order():
    mission = phone_voice._Mission(Mock(tools={}), "scope", "call")
    mission.record("Hello", role="assistant")
    mission.reserve_recipient(object())
    mission.record("Yes", role="assistant")
    mission.record("Friday?")
    assert mission.transcript == [
        {"speaker": "phone_agent", "text": "Hello"},
        {"speaker": "recipient", "text": "Friday?"},
        {"speaker": "phone_agent", "text": "Yes"},
    ]
    assert mission.turn_count == 1 and list(mission.heard) == ["Friday?"]


def test_greetings_and_untranscribed_speech_do_not_claim_the_next_question(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    chat = window._chat
    engine = window._engine
    engine._state = EngineState.ACTIVE
    session = engine._session = object()
    engine._session_settings = {"provider": "fish_audio"}
    engine._on_speech_start(object())  # a retired session
    chat.add_transcription("Hello", "assistant", True)
    chat.add_transcription("Hi", "user", True)
    engine._on_speech_start(session)
    chat.add_transcription("Sorry?", "assistant", True)
    engine._on_speech_start(session)
    chat.add_info("An intervening status row")
    chat.add_transcription("Of course", "assistant", True)
    chat.add_transcription("Can you help?", "user", True)
    assert [e["text"] for e in chat.snapshot()] == [
        "Hello",
        "Hi",
        "Sorry?",
        "Can you help?",
        "Of course",
    ]
    engine._on_speech_start(session)
    chat.end_session()
    chat.clear()
    engine._session_settings = {"provider": "gemini"}
    engine._on_speech_start(session)
    chat.add_transcription("Welcome", "assistant", True)
    chat.add_transcription("Hi", "user", True)
    assert [e["text"] for e in chat.snapshot()] == ["Welcome", "Hi"]
    engine._state = EngineState.IDLE
    engine._session = None
