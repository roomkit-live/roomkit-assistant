"""Compare stereo filters offline with known phrase examples and music levels."""

from __future__ import annotations

import argparse
import wave
from contextlib import ExitStack
from pathlib import Path

from roomkit_assistant.engine_audio import build_denoiser
from roomkit_assistant.wakeword.phrase import load_detector, not_ready_reason, split_phrases

from .comparison import Comparison
from .measurement import measure
from .protocol import Condition
from .report import save
from .scenes import SCENES, room_pairs
from .sources import read_phrase


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phrase", required=True)
    cases = parser.add_mutually_exclusive_group(required=True)
    cases.add_argument("--voices", type=Path, nargs="+", help="WAV clips of the target phrase")
    cases.add_argument("--controls", type=Path, nargs="+", help="WAV clips of other phrases")
    cases.add_argument("--music-only", action="store_true")
    parser.add_argument("--scenes", nargs="+", choices=SCENES, default=SCENES)
    parser.add_argument("--levels", nargs="+", type=int, default=[-6, -15])
    parser.add_argument("--seed", type=int, default=41)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("Use a new output file")
    files = args.voices or args.controls or []
    if len(files) > 30 or args.seed < 0 or any(not -60 <= n <= 0 for n in args.levels):
        parser.error("Use up to 30 clips, a nonnegative seed and levels from -60 to 0 dB")
    if len(split_phrases(args.phrase)) != 1:
        parser.error("Specify a single wake phrase")
    if reason := not_ready_reason(args.phrase):
        parser.error(reason)
    examples = [read_phrase(path) for path in files]
    plan = Condition("mac", "far", len(examples) or 6, 4)
    case = "wake" if args.voices else "control" if args.controls else "music"
    results = []
    with ExitStack() as stack:
        detector = load_detector(args.phrase, "balanced")
        stack.callback(detector.close)
        denoiser = build_denoiser("dpdfnet", 16000)
        if denoiser is None:
            parser.error("Install the DPDFNet model in Settings first")
        stack.callback(denoiser.close)
        if case != "wake":
            print("Control run. Every detection is a false wake.")
        print("Scene       Voice level    Current   Candidate   Quiet hits (current / candidate)")
        for scene in args.scenes:
            for level in args.levels if examples else [0]:
                frames = room_pairs(plan, scene, examples, level, args.seed)
                comparison = Comparison(detector, denoiser, True, compare_reflections=True)
                row = measure(plan, comparison, frames, live=False)
                row.update(
                    scene=scene, seed=args.seed, case=case, speech_db=level if examples else None
                )
                results.append(row)
                current = row["combinations"]["current"]
                candidate = row["combinations"]["room_listener"]
                label = f"{level} dB" if examples else "music only"
                print(
                    f"{scene:<12}{label:<15}{current['hits']}/{plan.trials}       "
                    f"{candidate['hits']}/{plan.trials}         "
                    f"{current['false_windows']} / {candidate['false_windows']}",
                    flush=True,
                )
    if args.output:
        save(args.output, results, simulated=True, denoise="dpdfnet", sensitivity="balanced")


if __name__ == "__main__":
    try:
        main()
    except (EOFError, OSError, RuntimeError, ValueError, wave.Error) as exc:
        raise SystemExit(f"Wake word benchmark — {exc}") from None
