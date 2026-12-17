"""Run the wake word lab separately from the desktop conversation engine."""

from __future__ import annotations

import argparse
import sys
import time
import wave
from collections import deque
from collections.abc import Callable, Generator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import ExitStack, closing
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .comparison import Comparison, Pair
    from .protocol import Condition

# Bound outstanding work by one standard five-prompt test, even on slower hosts.
_MAX_PENDING_MS = 30_000

_SCENARIOS = {
    "quiet": "Pause all music.",
    "room": "Play music on a separate device. Keep the Mac silent.",
    "mac": "Play the same music through the Mac speakers.",
}


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m roomkit_assistant.wakeword.lab", description=__doc__
    )
    parser.add_argument("--scenario", choices=[*_SCENARIOS, "all"], default="all")
    parser.add_argument("--distance", choices=["near", "far", "both"], default="both")
    parser.add_argument("--trials", type=int, default=5, help="Prompts per condition (1–30)")
    parser.add_argument(
        "--interval",
        type=int,
        choices=range(4, 11),
        default=5,
        help="Seconds per prompt or quiet window",
    )
    parser.add_argument(
        "--phrase", help="One wake phrase (defaults to your first configured phrase)"
    )
    parser.add_argument(
        "--sensitivity", choices=["cautious", "balanced", "responsive"], default="balanced"
    )
    parser.add_argument(
        "--denoise", choices=["dpdfnet", "gtcrn", "webrtc", "rnnoise", "none"], default="dpdfnet"
    )
    parser.add_argument(
        "--compare-compression",
        action="store_true",
        help="Compare the current Mac filter with a soft-limited speaker reference",
    )
    parser.add_argument("--input-device", type=int, help="Optional microphone index")
    parser.add_argument("--visual", action="store_true", help="Show large, silent prompts")
    parser.add_argument(
        "--simulate",
        type=Path,
        metavar="PHRASE.wav",
        help="Mix a short PCM16 example with synthetic music without opening devices",
    )
    parser.add_argument("--output", type=Path, help="Write measurements to a new JSON file")
    args = parser.parse_args()
    if not 1 <= args.trials <= 30:
        parser.error("--trials must be between 1 and 30")
    if args.compare_compression and args.scenario not in ("mac", "all"):
        parser.error("--compare-compression needs the Mac scenario")
    if args.output and args.output.exists():
        parser.error("Use a new output file")
    if args.simulate and (args.input_device is not None or args.visual):
        parser.error("--simulate uses no input device or cue window")
    return args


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


def run(args: argparse.Namespace) -> None:
    from roomkit_assistant.engine_audio import build_denoiser
    from roomkit_assistant.wakeword import playback
    from roomkit_assistant.wakeword.phrase import load_detector, not_ready_reason, split_phrases

    from .comparison import Comparison
    from .protocol import Condition
    from .report import compare_levels, display, save
    from .sources import capture, read_phrase, simulate

    scenarios = list(_SCENARIOS) if args.scenario == "all" else [args.scenario]
    distances = ["near", "far"] if args.distance == "both" else [args.distance]
    if args.phrase is None:
        from PySide6.QtCore import QSettings

        from roomkit_assistant.paths import SETTINGS_APPLICATION, SETTINGS_ORGANIZATION

        settings = QSettings(SETTINGS_ORGANIZATION, SETTINGS_APPLICATION)
        phrases = split_phrases(str(settings.value("room/wakeword_phrases", "")))
        if not phrases:
            raise ValueError("Configure a wake phrase in Settings or supply --phrase")
        args.phrase = phrases[0]
    if len(split_phrases(args.phrase)) != 1:
        raise ValueError("Specify a single wake phrase")
    if reason := not_ready_reason(args.phrase):
        raise RuntimeError(reason)
    sample = read_phrase(args.simulate) if args.simulate else None
    if sample is None:
        if not sys.stdin.isatty():
            raise RuntimeError("Use an interactive terminal for device measurements")
        if "mac" in scenarios and not playback.available():
            raise RuntimeError("Mac playback is unavailable. Use --scenario quiet or room.")
        print(
            "Close roomkit-assistant before testing. Only the Mac condition taps system audio, "
            "including calls."
        )
        print("Only local processing. Up to 30 seconds of audio can queue in memory.")
        print("No audio saved or sent. Inputs close before pending analysis finishes.")
    else:
        print("SIMULATION   ·   synthetic playback, no microphone or system tap")
    window = None
    if args.visual:
        from PySide6.QtWidgets import QApplication

        from .visual import CueWindow

        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        window = CueWindow(args.phrase)
    results = []
    with ExitStack() as resources:
        detector = load_detector(args.phrase, args.sensitivity)
        resources.callback(detector.close)
        denoiser = build_denoiser(args.denoise, 16000)
        if denoiser:
            resources.callback(denoiser.close)
        elif args.denoise != "none":
            raise RuntimeError(
                f"{args.denoise} unavailable. Install the model or use --denoise none."
            )
        for scenario in scenarios:
            for distance in distances:
                condition = Condition(scenario, distance, args.trials, args.interval)
                compare = args.compare_compression and scenario == "mac"
                if sample is None:
                    print(f"\n{scenario.upper()} / {distance}   ·   {condition.blocks // 50} s")
                    print(
                        _SCENARIOS[scenario],
                        "Stand near the Mac."
                        if distance == "near"
                        else "Stand about three metres away.",
                    )
                    print(f"Say “{args.phrase}” once per SPEAK NOW prompt. Stay quiet otherwise.")
                    access = "microphone and Mac playback" if scenario == "mac" else "microphone"
                    if input(f"Press Enter to start the {access}, or q to finish > ").strip():
                        break
                    frames = capture(condition, args.input_device)
                else:
                    frames = simulate(condition, sample, compress_speakers=compare)
                comparison = Comparison(
                    detector, denoiser, scenario == "mac", compare_compression=compare
                )
                if window:
                    window.start(condition)
                try:
                    result = measure(
                        condition,
                        comparison,
                        frames,
                        live=sample is None,
                        tick=window.tick if window else None,
                    )
                finally:
                    if window:
                        window.hide()
                        app.processEvents()
                results.append(result)
                display(result)
            else:
                continue
            break
    compare_levels(results)
    if args.output and results:
        save(
            args.output,
            results,
            simulated=sample is not None,
            denoise=args.denoise,
            sensitivity=args.sensitivity,
        )
        print(f"\nSaved measurements in {args.output}")


def main() -> int:
    args = arguments()
    try:
        run(args)
    except KeyboardInterrupt:
        print("\nTest interrupted.")
        return 130
    except (ImportError, ValueError, RuntimeError, EOFError, OSError, wave.Error) as exc:
        print(f"Wake word lab — {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
