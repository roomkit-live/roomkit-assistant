"""Terminal and opt-in JSON output for a wake word comparison."""

from __future__ import annotations

import json
from pathlib import Path


def display(result: dict) -> None:
    print(
        f"\n{result['scenario'].upper()} / {result['distance']}   ·   "
        f"{result['trials']} prompts and {result['controls']} quiet windows"
    )
    print(f"{'Path':<20} {'Hits':>7} {'False':>7} {'Cue to hit':>12} {'Ambient':>13}")
    for name, stats in {**result["paths"], **result["combinations"]}.items():
        delay = stats["median_cue_ms"]
        level = result["ambient_dbfs"].get(name)
        elapsed = f"{delay / 1000:.2f} s" if delay is not None else "—"
        ambient = f"{level:.1f} dBFS" if level is not None else "—"
        print(
            f"{name:<20} {stats['hits']:>7} {stats['false_windows']:>7} "
            f"{elapsed:>12} {ambient:>13}"
        )
    if "peak_pending_ms" in result:
        print(f"Peak audio queued     {result['peak_pending_ms']} ms")
        print(f"After capture         {result['drain_ms']} ms")
    if result["scenario"] == "mac":
        scores = result["combinations"]
        current = scores["current"]["hits"]
        if "mono_baseline" in scores:
            extra = current - scores["mono_baseline"]["hits"]
            print(f"Current vs mono detection difference  {extra:+d}")
        elif "agc_listener" in scores:
            before = scores["webrtc_listener"]["cue_to_first_ms"]
            after = scores["agc_listener"]["cue_to_first_ms"]
            gained = sum(a is None and b is not None for a, b in zip(before, after, strict=True))
            lost = sum(a is not None and b is None for a, b in zip(before, after, strict=True))
            print(f"Gain control          {gained} added, {lost} lost")
        else:
            candidate = next(
                k for k in ("room_listener", "webrtc_listener", "alternative") if k in scores
            )
            union = scores["all_paths"]["hits"]
            print(f"Only current          {union - scores[candidate]['hits']}")
            print(f"Only {candidate:<17} {union - current}")
        if "prompt_playback_ms" in result:
            times = ", ".join(str(ms) for ms in result["prompt_playback_ms"])
            print(f"Playback per prompt   {times} ms (of {result['prompt_ms']} ms each)")
        print(f"Paired playback blocks  {result['paired_blocks']}/{result['scored_blocks']}")
        for name, delay in result["playback_delay_ms"].items():
            print(f"{name.capitalize()} playback delay  {delay:.1f} ms")
    for warning in result["warnings"]:
        print(f"Warning — {warning}")


def compare_levels(results: list[dict]) -> None:
    for distance in ("near", "far"):
        levels = {
            item["scenario"]: item["ambient_dbfs"]["raw"]
            for item in results
            if item["distance"] == distance
        }
        if "room" in levels and "mac" in levels:
            delta = levels["mac"] - levels["room"]
            print(f"\nMac minus room music at the microphone ({distance})  {delta:+.1f} dB")
            if abs(delta) > 3:
                print("Adjust the player volumes and repeat for a closer level match.")


def save(
    path: Path, results: list[dict], *, simulated: bool, denoise: str, sensitivity: str
) -> None:
    # No phrase, device identifiers, file paths, transcriptions or PCM.
    version = 3
    if any("room_listener" in row["combinations"] for row in results):
        version = 7
    elif any("agc_listener" in row["combinations"] for row in results):
        version = 6
    elif any("webrtc_listener" in row["combinations"] for row in results):
        version = 5
    elif any("alternative" in row["combinations"] for row in results):
        version = 4
    report = {
        "format": f"wake-word-lab/{version}",
        "source": "simulation" if simulated else "live",
        "denoise": denoise,
        "sensitivity": sensitivity,
        "conditions": results,
    }
    with path.open("x", encoding="utf-8") as dest:
        json.dump(report, dest, indent=2, allow_nan=False)
        dest.write("\n")
