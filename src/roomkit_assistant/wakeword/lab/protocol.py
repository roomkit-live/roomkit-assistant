"""Repeatable timed wake attempts and control windows without audio storage."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import median

from .comparison import Observation
from .compression import ALTERNATIVE, CURRENT, ReferenceChoice

BLOCK_MS = 20
WARMUP = 100
PROMPT_MS = 2000


@dataclass(frozen=True)
class Condition:
    scenario: str
    distance: str
    trials: int
    interval: int = 5

    @property
    def window_blocks(self) -> int:
        return self.interval * 1000 // BLOCK_MS

    @property
    def blocks(self) -> int:
        # Two seconds to learn the room, then a negative control on each side.
        return WARMUP + (self.trials + 2) * self.window_blocks

    def window(self, index: int) -> int:
        return (index - WARMUP) // self.window_blocks

    def speaking_prompt(self, index: int) -> bool:
        offset = (index - WARMUP) % self.window_blocks
        return 1 <= self.window(index) <= self.trials and offset * BLOCK_MS < PROMPT_MS

    def cue(self, index: int) -> str | None:
        if index == 0:
            return "Stay quiet while the filters settle."
        slot = self.window(index)
        if (index - WARMUP) % self.window_blocks:
            return None
        if slot == 0 or slot > self.trials:
            return "STAY QUIET   ·   checking for false wakes"
        return f"SPEAK NOW   ·   {slot}/{self.trials}   ·   say the phrase once"


def _db(power: float) -> float:
    return round(10 * math.log10(max(1e-12, power)), 1)


class Score:
    def __init__(self, condition: Condition, names: list[str]):
        self.condition = condition
        self.names = names
        self.first: dict[str, dict[int, int]] = {name: {} for name in names}
        self._selector = ReferenceChoice() if "compressed" in names else None
        if self._selector:
            self.first["adaptive"] = {}
        self._ambient: dict[str, float] = defaultdict(float)
        self._counts: Counter[str] = Counter()
        self._windows: list[dict[str, float]] = [
            defaultdict(float) for _ in range(condition.trials + 2)
        ]
        self._window_counts: list[Counter[str]] = [Counter() for _ in self._windows]
        self._lags: dict[str, list[float]] = defaultdict(list)
        self.clipped = 0
        self.paired = 0
        self.active = 0
        self._prompt_playback_ms = [0] * condition.trials
        self.total = 0

    def add(self, observation: Observation) -> None:
        index = self.total
        self.total += 1
        selected = self._selector.select(observation.power) if self._selector else None
        slot = self.condition.window(index)
        if slot < 0:
            return
        self.clipped += int(observation.clipped)
        if "reference" in observation.power:
            self.paired += 1
            if observation.power["reference"] > 1e-8:
                self.active += 1
                if self.condition.speaking_prompt(index):
                    self._prompt_playback_ms[slot - 1] += BLOCK_MS
        for name, power in observation.power.items():
            self._windows[slot][name] += power
            self._window_counts[slot][name] += 1
        if slot in (0, self.condition.trials + 1):
            for name, power in observation.power.items():
                self._ambient[name] += power
                self._counts[name] += 1
            for name, lag in observation.delays_ms.items():
                self._lags[name].append(lag)
        offset = ((index - WARMUP) % self.condition.window_blocks + 1) * BLOCK_MS
        for name in observation.matches:
            self.first[name].setdefault(slot, offset)
        if selected and observation.matches & selected:
            self.first["adaptive"].setdefault(slot, offset)

    def _summary(self, names: list[str]) -> dict:
        slots: dict[int, int] = {}
        for name in names:
            for slot, offset in self.first[name].items():
                slots[slot] = min(offset, slots.get(slot, offset))
        hits = [slots.get(i) for i in range(1, self.condition.trials + 1)]
        times = [time for time in hits if time is not None]
        return {
            "hits": len(times),
            "false_windows": len(slots) - len(times),
            "cue_to_first_ms": hits,
            "median_cue_ms": median(times) if times else None,
        }

    def report(self) -> dict:
        condition = self.condition
        if self.total != condition.blocks:
            raise ValueError("Incomplete condition")
        paths = {name: self._summary([name]) for name in self.names}
        ambient = {name: _db(total / self._counts[name]) for name, total in self._ambient.items()}

        def combination(*paths: str) -> dict:
            return self._summary([name for name in self.names if name.split("+")[0] in paths])

        tests = {"current": self._summary([name for name in self.names if name in CURRENT])}
        warnings = []
        if self.clipped:
            warnings.append("Microphone clipping detected.")
        if condition.scenario == "mac":
            if self._selector:
                tests["alternative"] = self._summary([n for n in self.names if n in ALTERNATIVE])
                tests["adaptive"] = self._summary(["adaptive"])
            elif "reflections" in self.names:
                tests["room_listener"] = combination("raw", "reflections", "reflections_residual")
            elif "webrtc" in self.names:
                tests["webrtc_listener"] = combination("raw", "webrtc")
                if "webrtc_agc" in self.names:
                    tests["agc_listener"] = combination("raw", "webrtc_agc")
            else:
                tests["mono_baseline"] = combination("raw", "mono")
                tests["stereo_only"] = combination("raw", "stereo")
                if "residual" in self.names:
                    tests["with_extra_denoise"] = combination("raw", "stereo", "residual")
            tests["all_paths"] = self._summary(self.names)
            if self.paired < 0.95 * (self.total - WARMUP):
                warnings.append("Playback timing gaps. Repeat before comparing filters.")
            if self.active < 0.5 * (self.total - WARMUP):
                warnings.append("Little or no Mac playback. Check the player and permission.")
            elif "side" in ambient and ambient["side"] < ambient["reference"] - 30:
                warnings.append("The two playback channels were nearly identical.")
        report = {
            "scenario": condition.scenario,
            "distance": condition.distance,
            "trials": condition.trials,
            "controls": 2,
            "warmup_ms": WARMUP * BLOCK_MS,
            "window_ms": condition.window_blocks * BLOCK_MS,
            "paths": paths,
            "combinations": tests,
            "ambient_dbfs": ambient,
            "window_dbfs": [
                {name: _db(power / counts[name]) for name, power in window.items()}
                for window, counts in zip(self._windows, self._window_counts, strict=True)
            ],
            "playback_delay_ms": {k: round(median(v), 2) for k, v in self._lags.items()},
            "clipped_blocks": self.clipped,
            "paired_blocks": self.paired,
            "active_reference_blocks": self.active,
            "scored_blocks": self.total - WARMUP,
            "warnings": warnings,
        }
        if "agc_listener" in tests or "room_listener" in tests:
            report["prompt_ms"] = PROMPT_MS
            report["prompt_playback_ms"] = self._prompt_playback_ms
        return report
