"""Run ordered wake word comparisons on live or generated frames."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Generator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import closing
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .comparison import Comparison, Pair
    from .protocol import Condition

# Bound outstanding work by one standard five-prompt test, even on slower hosts.
_MAX_PENDING_MS = 30_000


def measure(
    condition: Condition,
    comparison: Comparison,
    frames: Generator[Pair, None, None],
    *,
    live: bool,
    tick: Callable[[int], None] | None = None,
) -> dict:
    from .protocol import BLOCK_MS, Score

    score = Score(condition, comparison.names)

    def evaluate(pair: Pair, reset: bool) -> None:
        if reset:
            comparison.reset_decoders()
        score.add(comparison.process(pair))

    # Keep taps and visual cues on the capture clock. One ordered worker
    # absorbs decoder bursts without changing which window owns a block.
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wake-lab") if live else None
    pending: deque[Future[None]] = deque()
    peak = 0
    try:
        with closing(frames):
            for index, pair in enumerate(frames):
                if tick:
                    tick(index)
                cue = condition.cue(index)
                if worker is None:
                    evaluate(pair, bool(cue))
                    continue
                if cue:
                    print(f"\n  {cue}", flush=True)
                while pending and pending[0].done():
                    pending.popleft().result()
                if len(pending) >= _MAX_PENDING_MS // BLOCK_MS:
                    raise RuntimeError("Decoder buffer full. Use a shorter run or fewer filters.")
                pending.append(worker.submit(evaluate, pair, bool(cue)))
                peak = max(peak, len(pending))
        # Capture is over. Finish the comparison in order, keeping Escape
        # responsive and never moving a detection into a later cue window.
        closed_at = time.monotonic()
        if tick and pending:
            tick(condition.blocks)
            while not pending[-1].done():
                wait((pending[-1],), timeout=0.05)
                tick(condition.blocks)
        for task in pending:
            task.result()
        report = score.report()
        if live:
            report["peak_pending_ms"] = peak * BLOCK_MS
            report["drain_ms"] = round((time.monotonic() - closed_at) * 1000)
        return report
    finally:
        if worker is not None:
            worker.shutdown(cancel_futures=True)
        comparison.close()
