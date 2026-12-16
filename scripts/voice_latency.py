"""Replay one French utterance through Cohere Nano and Phonon without an LLM or devices."""

from __future__ import annotations

import argparse
import asyncio
import statistics
import wave
from contextlib import AsyncExitStack
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

from roomkit import HookResult, HookTrigger, RoomKit, VoiceChannel
from roomkit.models.channel import ChannelBinding
from roomkit.models.context import RoomContext
from roomkit.models.enums import ChannelType
from roomkit.models.event import EventSource, RoomEvent, TextContent
from roomkit.voice.audio_frame import AudioFrame
from roomkit.voice.backends._local_speaker import LocalSpeaker, SpeakerBlock
from roomkit.voice.backends.mock import MockVoiceBackend
from roomkit.voice.pipeline import AudioPipelineConfig
from roomkit.voice.pipeline.vad.base import VADEventType
from roomkit.voice.utils import pcm16_rms

from roomkit_assistant import mlx_stt
from roomkit_assistant.engine_vc import VoiceChannelMixin
from roomkit_assistant.model_cache import ModelCache
from roomkit_assistant.vc_stt import build_turn_vad, recognition_options

BLOCK_MS = 20
BLOCK_S = BLOCK_MS / 1000
FRAME_BYTES = 16000 * BLOCK_MS // 1000 * 2
SILENCE = bytes(FRAME_BYTES)
THRESHOLD = 300  # EnergyVADProvider default, in PCM16 units
REPLY = "Très bien, je vous ai entendu."


def read_clip(path: Path) -> list[bytes]:
    with wave.open(str(path)) as source:
        if (source.getframerate(), source.getsampwidth(), source.getnchannels()) != (16000, 2, 1):
            raise ValueError("Use a mono 16 kHz PCM16 WAV.")
        if source.getnframes() > 30 * 16000:
            raise ValueError("Use a single utterance of at most 30 seconds.")
        frames = []
        while data := source.readframes(FRAME_BYTES // 2):
            frames.append(data.ljust(FRAME_BYTES, b"\0"))
    while frames and pcm16_rms(frames[-1]) < THRESHOLD:
        frames.pop()
    if not frames:
        raise ValueError("No speech above the energy threshold.")
    return [SILENCE] * 20 + frames


def check_turn(frames: list[bytes], silence_ms: int) -> str | None:
    """Reject premature endpoints before a short result can skew the median."""
    vad = build_turn_vad({"vad_silence_ms": str(silence_ms)}, "cpu")
    for i, data in enumerate(frames + [SILENCE] * (silence_ms // BLOCK_MS + 1)):
        event = vad.process(AudioFrame(data=data), "check")
        if event and event.type == VADEventType.SPEECH_END:
            return "speech ended before the last active frame" if i < len(frames) else None
    return "no complete utterance detected"


class ReplayBackend(MockVoiceBackend):
    """Drive RoomKit's local playout buffer at device cadence without opening a speaker."""

    def __init__(self, rate: int) -> None:
        super().__init__()
        self.rate = rate
        self.voice_at: float | None = None
        self.underruns = 0

    async def send_audio(self, session, audio):
        self.voice_at = None
        drained = False

        def played(block: SpeakerBlock) -> None:
            nonlocal drained
            if block.written and self.voice_at is None and pcm16_rms(block.data) >= THRESHOLD:
                self.voice_at = perf_counter()
            drained = block.drained

        speaker = LocalSpeaker(
            None,
            sample_rate=self.rate,
            channels=1,
            block_duration_ms=BLOCK_MS,
            device=None,
            prebuffer_ms=120,
            on_block=played,
            on_written=lambda *_: None,
        )

        async def consume() -> None:
            samples = self.rate * BLOCK_MS // 1000
            taken = 0
            start = perf_counter()
            while not drained:
                taken += samples
                await asyncio.sleep(max(0, start + taken / self.rate - perf_counter()))
                # Equivalent to the device taking one block and reporting its playhead.
                speaker._take(samples)
                speaker._report(taken)

        def enqueue(data: bytes) -> None:
            if data and speaker.append(data)[0] != len(data):
                raise RuntimeError("Reply exceeded the speaker buffer.")

        self.start_playing(session)
        try:
            speaker.begin_response()
            async with asyncio.TaskGroup() as group:
                group.create_task(consume())
                if isinstance(audio, bytes):
                    enqueue(audio)
                else:
                    async for chunk in audio:
                        enqueue(chunk.data)
                speaker.end_response()
            self.underruns = speaker.underruns
        finally:
            self.stop_playing(session)


async def replay(backend, session, frames: list[bytes], final: asyncio.Future[float]) -> float:
    """Return the arrival time of the last active input frame."""
    start = perf_counter()
    for index, data in enumerate(frames, 1):
        await asyncio.sleep(max(0, start + index * BLOCK_S - perf_counter()))
        if final.done():
            raise RuntimeError("Premature final transcript.")
        end = perf_counter()
        await backend.simulate_audio_received(session, AudioFrame(data=data))

    # Keep feeding silence to the VAD while waking immediately on the final.
    deadline = start + len(frames) * BLOCK_S
    while not final.done():
        deadline += BLOCK_S
        await asyncio.wait([final], timeout=max(0, deadline - perf_counter()))
        if not final.done():
            await backend.simulate_audio_received(session, AudioFrame(data=SILENCE))
    return end


async def stream_reply(channel: VoiceChannel, room) -> float:
    """Supply the next words now, then finish the second sentence 750 ms later."""
    if not channel.supports_streaming_delivery:
        raise RuntimeError("This TTS configuration waits for the whole reply.")
    binding = ChannelBinding(room_id=room.id, channel_id="voice", channel_type=ChannelType.VOICE)
    event = RoomEvent(
        room_id=room.id,
        source=EventSource(channel_id="replay", channel_type=ChannelType.AI),
        content=TextContent(body=""),
    )
    complete_at = None

    async def words():
        nonlocal complete_at
        yield REPLY + " Je "
        await asyncio.sleep(0.750)
        complete_at = perf_counter()
        yield "vous écoute."

    await channel.deliver_stream(
        words(), event, binding, RoomContext(room=room, bindings=[binding])
    )
    if complete_at is None:
        raise RuntimeError("Spoken reply stopped before reading the last sentence.")
    return complete_at


async def measure(
    frames: list[bytes], silence_ms: int, runs: int, *, previews: bool = True, stream: bool = False
) -> None:
    if reason := check_turn(frames, silence_ms):
        print(f"{silence_ms} ms skipped ({reason})")
        return

    settings = dict(
        vc_stt_provider="mlx_audio",
        vc_mlx_model=mlx_stt.NANO.id,
        vc_stt_previews=previews,
        stt_language="fr",
        vc_tts_provider="phonon",
        vc_phonon_model="phonon-40m-fr",
        vc_phonon_voice="Noémie",
        vad_silence_ms=str(silence_ms),
    )
    async with AsyncExitStack() as stack:
        cache = ModelCache()
        stack.push_async_callback(cache.close)
        owner = SimpleNamespace(
            _model_cache=cache, loading_status=SimpleNamespace(emit=lambda _: None)
        )
        stt, _ = await VoiceChannelMixin._build_stt(owner, settings, "cpu")
        tts, rate = await VoiceChannelMixin._build_tts(owner, settings, "cpu")
        backend = ReplayBackend(rate)
        kit = RoomKit(stt=stt, voice=backend)
        stack.push_async_callback(kit.close)
        pipeline = AudioPipelineConfig(vad=build_turn_vad(settings, "cpu"))
        channel = VoiceChannel(
            "voice",
            stt=stt,
            tts=tts,
            backend=backend,
            pipeline=pipeline,
            **recognition_options(settings, stt),
        )
        kit.register_channel(channel)
        room = await kit.create_room()
        await kit.attach_channel(room.id, "voice")

        @kit.hook(HookTrigger.ON_PARTIAL_TRANSCRIPTION)
        async def on_preview(event, ctx):
            nonlocal preview_count
            if event.text.strip() and not final.done():
                preview_count += 1
            return HookResult.allow()

        @kit.hook(HookTrigger.ON_TRANSCRIPTION)
        async def on_final(event, ctx):
            if event.text.strip() and not final.done():
                final.set_result(perf_counter())
            return HookResult.allow()

        totals = []
        for run in range(1, runs + 1):
            preview_count = 0
            final = asyncio.get_running_loop().create_future()
            session = await kit.connect_voice(room.id, f"replay-{run}", "voice")
            channel.set_stt_language(session, "fr-CA")
            async with asyncio.timeout(len(frames) * BLOCK_S + 30):
                end = await replay(backend, session, frames, final)
                if stream:
                    complete_at = await stream_reply(channel, room)
                else:
                    complete_at = None
                    await channel.say(session, REPLY)
            if backend.voice_at is None or backend.voice_at < final.result():
                raise RuntimeError("No voiced reply reached the speaker buffer.")
            total = (backend.voice_at - end) * 1000
            totals.append(total)
            lead = (
                f"  voice lead {(complete_at - backend.voice_at) * 1000:+.1f} ms"
                if complete_at is not None
                else ""
            )
            print(
                f"{silence_ms} ms run {run}  end → final {(final.result() - end) * 1000:.1f} ms"
                f"  final → voice {(backend.voice_at - final.result()) * 1000:.1f} ms"
                f"  total {total:.1f} ms  previews {preview_count}"
                f"  underruns {backend.underruns}{lead}",
                flush=True,
            )
            await kit.disconnect_voice(session)
        print(f"{silence_ms} ms median {statistics.median(totals):.1f} ms")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path, help="one French utterance, mono PCM16 at 16 kHz")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument(
        "--stream-reply", action="store_true", help="Feed a two-sentence reply in two stages"
    )
    parser.add_argument("--no-previews", action="store_true", help="Run only the final STT pass")
    parser.add_argument("--silence-ms", type=int, nargs="+", default=[800, 600, 400])
    args = parser.parse_args()
    if args.runs < 1 or any(not 1 <= ms <= 5000 for ms in args.silence_ms):
        parser.error("Use at least one run and silence thresholds between 1 and 5000 ms.")
    try:
        frames = read_clip(args.wav)
    except (ValueError, OSError, wave.Error, EOFError) as exc:
        parser.error(str(exc) or "Invalid WAV.")
    for ms in args.silence_ms:
        await measure(
            frames, ms, args.runs, previews=not args.no_previews, stream=args.stream_reply
        )


if __name__ == "__main__":
    asyncio.run(main())
