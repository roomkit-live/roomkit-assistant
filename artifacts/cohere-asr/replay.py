"""Replay one French utterance at a time with RoomKit. No microphone or network."""

import argparse
import asyncio
import json
import struct
import time
import wave
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

from roomkit.voice import AudioChunk, TranscriptionResult
from roomkit.voice.stt import SherpaOnnxSTTProvider, STTProvider

from roomkit_assistant.model_manager import build_stt_config

RATE = 16000
BYTES_PER_SECOND = RATE * 2
FRAME = BYTES_PER_SECOND // 50  # 20 ms


def append(passage: bytearray, chunk: AudioChunk) -> None:
    if (chunk.sample_rate, chunk.channels, chunk.format) != (RATE, 1, "pcm_s16le"):
        raise ValueError("This experiment accepts mono PCM16 at 16 kHz only")
    if len(passage) + len(chunk.data) > 35 * BYTES_PER_SECOND:
        raise ValueError("Split long passages before this experiment")
    passage.extend(chunk.data)


class HybridSTT(STTProvider):
    """One VAD passage per call. Only the second recognizer can commit a turn."""

    def __init__(self, preview: STTProvider, final: STTProvider):
        self.preview = preview
        self.final = final

    @property
    def supports_streaming(self) -> bool:
        return True

    async def transcribe(self, audio, *, language=None):
        return await self.final.transcribe(audio)

    async def transcribe_stream(self, audio_stream, *, language=None):
        passage = bytearray()

        async def remember():
            async for chunk in audio_stream:
                append(passage, chunk)
                yield chunk

        last = ""
        async for part in self.preview.transcribe_stream(remember()):
            if part.text and part.text != last:
                last = part.text
                yield TranscriptionResult(text=last, is_final=False)
        if passage:
            yield await self.final.transcribe(AudioChunk(data=bytes(passage)))


class Cohere(STTProvider):
    """One sequential benchmark client. Discard the worker after any failed request."""

    def __init__(self, worker):
        self.worker = worker

    async def transcribe(self, audio, *, language=None):
        data = audio.data
        async with asyncio.timeout(20):
            self.worker.stdin.write(struct.pack("<I", len(data)) + data)
            await self.worker.stdin.drain()
            reply = json.loads(await self.worker.stdout.readline())
        return TranscriptionResult(text=reply["text"], is_final=True)


async def frames(pcm: bytes, start: float) -> AsyncIterator[AudioChunk]:
    for offset in range(0, len(pcm), FRAME):
        data = pcm[offset : offset + FRAME]
        deadline = start + (offset + len(data)) / BYTES_PER_SECOND
        await asyncio.sleep(max(0, deadline - time.perf_counter()))
        yield AudioChunk(data=data)


class RepeatedSTT(STTProvider):
    """One VAD passage per stream, decoded every 600 ms with the same ASR."""

    def __init__(self, backend: STTProvider):
        self.backend = backend

    @property
    def supports_streaming(self) -> bool:
        return True

    async def transcribe(self, audio, *, language=None):
        return await self.backend.transcribe(audio)

    async def transcribe_stream(self, audio_stream, *, language=None):
        pcm = bytearray()
        ready = asyncio.Event()
        step = 30 * FRAME
        threshold = step

        async def ingest():
            try:
                async for chunk in audio_stream:
                    append(pcm, chunk)
                    if chunk.is_final:
                        break
                    if len(pcm) >= threshold:
                        ready.set()
            finally:
                ready.set()

        reader = asyncio.create_task(ingest())
        last = ""
        try:
            while not reader.done():
                await ready.wait()
                if reader.done():
                    break
                ready.clear()
                # Keep one preview in flight and coalesce audio received during it.
                threshold = len(pcm) + step
                part = await self.transcribe(AudioChunk(data=bytes(pcm)))
                if not reader.done() and part.text and part.text != last:
                    last = part.text
                    yield replace(part, is_final=False)
            await reader
            if pcm:
                yield await self.transcribe(AudioChunk(data=bytes(pcm)))
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)


async def measure(mode, path, pcm, hybrid, cohere):
    start = time.perf_counter()
    duration = len(pcm) / BYTES_PER_SECOND
    provider = hybrid if mode == "hybrid" else RepeatedSTT(cohere)
    stream = provider.transcribe_stream(frames(pcm, start))
    events = []
    async for item in stream:
        elapsed = time.perf_counter() - start
        events.append(dict(ms=round(elapsed * 1000), final=item.is_final, text=item.text))
    assert sum(e["final"] for e in events) == 1 and events[-1]["final"]
    print(
        json.dumps(
            dict(
                sample=path.stem,
                mode=mode,
                audio_ms=round(duration * 1000),
                first_partial_ms=events[0]["ms"] if len(events) > 1 else None,
                after_eof_ms=round((elapsed - duration) * 1000),
                events=events,
            ),
            ensure_ascii=False,
        ),
        flush=True,
    )


def read(path):
    with wave.open(str(path), "rb") as f:
        if (f.getframerate(), f.getsampwidth(), f.getnchannels()) != (RATE, 2, 1):
            raise ValueError("Expected PCM16 mono WAV at 16 kHz")
        if not 0 < f.getnframes() <= RATE * 35:
            raise ValueError("Use one passage up to 35 seconds per file")
        return f.readframes(f.getnframes())


async def main(args):
    config = build_stt_config("kroko-streaming-fr", language="fr")
    # RoomKit owns endpointing. Do not let Kroko cut a passage in half.
    kroko = SherpaOnnxSTTProvider(replace(config, enable_endpoint_detection=False))
    await kroko.warmup()
    start = time.perf_counter()
    worker = await asyncio.create_subprocess_exec(
        args.python,
        "-u",
        Path(__file__).with_name("mlx_worker.py"),
        args.model,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        ready = json.loads(await asyncio.wait_for(worker.stdout.readline(), timeout=60))
        ready["startup_ms"] = round((time.perf_counter() - start) * 1000)
        cohere = Cohere(worker)
        hybrid = HybridSTT(kroko, cohere)
        samples = [(f, read(f)) for f in args.wav]
        start = time.perf_counter()
        await cohere.transcribe(AudioChunk(data=samples[0][1]))
        ready["first_decode_ms"] = round((time.perf_counter() - start) * 1000)
        print(json.dumps(ready), flush=True)
        for path, pcm in samples:
            for mode in ("hybrid", "repeated"):
                await measure(mode, path, pcm, hybrid, cohere)
    finally:
        worker.stdin.close()
        try:
            await asyncio.wait_for(worker.wait(), timeout=5)
        except TimeoutError:
            worker.kill()
            await worker.wait()
        await kroko.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("python", type=Path, help="Python interpreter with mlx-audio")
    parser.add_argument("model", type=Path, help="MLX checkpoint directory")
    parser.add_argument("wav", nargs="+", type=Path)
    asyncio.run(main(parser.parse_args()))
