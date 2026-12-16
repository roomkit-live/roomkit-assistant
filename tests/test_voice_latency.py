"""Exercise the local benchmark without downloading a model or opening a device."""

import asyncio
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def benchmark(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import voice_latency

    return voice_latency


def test_turn_rejects_a_pause_that_would_trigger_an_early_reply(benchmark, tmp_path):
    path = tmp_path / "turn.wav"
    speech = b"\x00\x10" * 6400  # 400 ms
    pause = bytes(16000)  # 500 ms
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(speech + pause + speech + pause)
    clip = benchmark.read_clip(path)
    assert clip[-1] == speech[-benchmark.FRAME_BYTES :]
    assert benchmark.check_turn(clip, 400) is not None
    assert benchmark.check_turn(clip, 600) is None


def test_silence_has_no_latency_reference(benchmark, tmp_path):
    path = tmp_path / "quiet.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(bytes(16000))
    with pytest.raises(ValueError, match="No speech"):
        benchmark.read_clip(path)


@pytest.mark.asyncio
async def test_playout_ignores_silence_and_drains_short_answers(benchmark):
    backend = benchmark.ReplayBackend(24000)
    session = SimpleNamespace(id="test")
    async with asyncio.timeout(2):
        await backend.send_audio(session, b"\x00\x10" * 480)
        assert backend.voice_at is not None
        assert backend.underruns == 0
        await backend.send_audio(session, bytes(960))
        assert backend.voice_at is None
        assert not backend.is_playing(session)


@pytest.mark.asyncio
async def test_replay_feeds_silence_until_the_final(benchmark):
    final = asyncio.get_running_loop().create_future()
    speech = b"\x00\x10" * 320
    received = []

    async def receive(session, frame):
        received.append(frame.data)
        if len(received) == 3:
            final.set_result(True)

    backend = SimpleNamespace(simulate_audio_received=receive)
    async with asyncio.timeout(2):
        await benchmark.replay(backend, None, [speech], final)
    assert received == [speech, bytes(640), bytes(640)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("options", "enabled"), [([], True), (["--no-previews"], False)])
async def test_replay_can_compare_the_same_file_with_and_without_previews(
    benchmark, monkeypatch, options, enabled
):
    from unittest.mock import AsyncMock

    frames = [b"audio"]
    measure = AsyncMock()
    monkeypatch.setattr(benchmark, "read_clip", lambda path: frames)
    monkeypatch.setattr(benchmark, "measure", measure)
    monkeypatch.setattr(
        "sys.argv", ["voice_latency.py", "turn.wav", "--silence-ms", "600", *options]
    )
    await benchmark.main()
    measure.assert_awaited_once_with(frames, 600, 3, previews=enabled, stream=False)


@pytest.mark.asyncio
async def test_streamed_reply_reaches_delivery_in_order(benchmark, monkeypatch):
    from unittest.mock import AsyncMock

    from roomkit.models.room import Room

    sleep = AsyncMock()
    monkeypatch.setattr(benchmark.asyncio, "sleep", sleep)
    room = Room(id="replay")
    channel = SimpleNamespace(supports_streaming_delivery=True)

    async def deliver(words, event, binding, context):
        assert event.room_id == context.room.id == room.id
        assert binding.channel_id == "voice"
        assert await anext(words) == benchmark.REPLY + " Je "
        sleep.assert_not_awaited()
        assert await anext(words) == "vous écoute."
        sleep.assert_awaited_once_with(0.750)

    channel.deliver_stream = deliver
    assert await benchmark.stream_reply(channel, room) > 0
    channel.supports_streaming_delivery = False
    with pytest.raises(RuntimeError, match="whole reply"):
        await benchmark.stream_reply(channel, room)
