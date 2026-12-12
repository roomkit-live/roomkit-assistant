"""Opt-in local device arrivals. Never forward an inventory or device instructions."""

from __future__ import annotations

from typing import Any

import roomkit_tools
from roomkit.models import EventReport, InboundMessage, TextContent
from roomkit.sources import SourceProvider
from roomkit_tools import reported_events

from roomkit_assistant.desktop_events import summary

SETTING = "network_events"
SOURCE = "network-arrivals"
NOTICE = "A new device appeared on your local network."
_stream = getattr(roomkit_tools, "NetworkEventSource", None)


def available() -> bool:
    return _stream is not None


def _arrival(event: dict[str, Any]) -> InboundMessage | None:
    if event.get("kind") != "device_appeared":
        return None
    # Device labels are untrusted. Only the local, silent report may show one.
    device = event["device"]
    name = summary(str(device.get("name") or device.get("model") or ""), limit=80)
    return InboundMessage(
        channel_id=SOURCE,
        sender_id=SOURCE,
        content=TextContent(body=f"New network device · {name}" if name else NOTICE),
        report=EventReport(source=SOURCE, kind="device_appeared"),
    )


def source() -> SourceProvider:
    if _stream is None:
        raise RuntimeError("Network observations are unavailable")
    return reported_events(SOURCE, _stream.create, to_message=_arrival)
