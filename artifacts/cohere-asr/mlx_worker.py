"""Isolated MLX process for the French speech recognition experiment."""

import json
import struct
import sys
import time
from pathlib import Path

import mlx.core as mx
import numpy as np
from mlx_audio.stt import load


def serve(directory: Path) -> None:
    model = load(directory.resolve())
    print(json.dumps({"device": str(mx.default_device())}), flush=True)
    while header := sys.stdin.buffer.read(4):
        (size,) = struct.unpack("<I", header)
        if not 0 < size <= 35 * 32_000 or size % 2:
            raise ValueError("Expected up to 35 seconds of mono PCM16 at 16 kHz")
        pcm = sys.stdin.buffer.read(size)
        if len(pcm) != size:
            raise EOFError("Truncated audio")
        audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        started = time.perf_counter()
        result = model.generate(
            audio, language="fr", sample_rate=16000, transcript_mode="clean", max_tokens=256
        )
        elapsed = time.perf_counter() - started
        print(
            json.dumps({"text": result.text.strip(), "ms": round(elapsed * 1000, 1)}), flush=True
        )


if __name__ == "__main__":
    serve(Path(sys.argv[1]))
