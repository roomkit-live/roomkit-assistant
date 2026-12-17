"""Model contracts shared by Conversation, profiles and calls. No native imports at startup."""

from __future__ import annotations

import re
from typing import Any, NotRequired, TypedDict

GEMINI_LIVE_1 = "gemini-live-1"
GEMINI_DUPLEX_1 = "gemini-live-duplex-1"
NATIVE_GEMINI = (GEMINI_LIVE_1, GEMINI_DUPLEX_1)
FISH_MODEL = "realtime-1-mini"


def check_fish_voice(voice: str) -> None:
    if voice and not re.fullmatch("[0-9a-f]{32}", voice):
        raise ValueError(
            "Use a 32-character lowercase hexadecimal Fish Audio voice ID or leave it blank."
        )


def gemini_duplex(settings: dict) -> bool:
    return (
        settings.get("provider", "gemini") == "gemini" and settings.get("model") == GEMINI_DUPLEX_1
    )


class ChannelRates(TypedDict):
    input_sample_rate: int
    output_sample_rate: int
    transport_sample_rate: NotRequired[int]


def channel_rates(provider: Any, rate: int) -> ChannelRates:
    """Keep device/AEC rates stable. RoomKit resamples PCM at the channel boundary.

    The phone transport supplies the actual negotiated codec rates in session metadata.
    """
    if getattr(provider, "model_name", None) in NATIVE_GEMINI:
        return ChannelRates(
            input_sample_rate=16000, output_sample_rate=24000, transport_sample_rate=rate
        )
    return ChannelRates(input_sample_rate=rate, output_sample_rate=rate)
