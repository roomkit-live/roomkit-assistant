"""Opt-in local device arrivals. Never forward an inventory or device instructions."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import roomkit_tools
from roomkit.models import EventReport, InboundMessage, TextContent
from roomkit.sources import SourceProvider
from roomkit_tools import reported_events

from roomkit_assistant.desktop_events import summary

SETTING = "network_events"
SOURCE = "network-arrivals"
NOTICE = "A new device appeared on your local network."
RETURN_NOTICE = "A device returned to your local network."
_stream = getattr(roomkit_tools, "NetworkEventSource", None)


def available() -> bool:
    return _stream is not None


def _services(device: dict[str, Any]) -> list[str]:
    """Prefer well-known service labels. Fall back to a DNS-SD type, never an instance."""
    services: list[str] = []
    for service in device.get("services") or ():
        label = service.get("label")
        if not label:
            label = service.get("kind", "")
            if not re.fullmatch(r"_[a-zA-Z0-9-]{1,63}\._(?:tcp|udp)", label):
                continue
        name = summary(label, limit=72)
        if name and name not in services:
            services.append(name)
            if len(services) == 8:
                break
    return services


@dataclass(frozen=True)
class DeviceWatch:
    include_returns: bool = False
    share_model: bool = False
    share_services: bool = False

    def __call__(self) -> SourceProvider:
        if _stream is None:
            raise RuntimeError("Network observations are unavailable")
        return reported_events(SOURCE, _stream.create, to_message=self._arrival)

    def _arrival(self, event: dict[str, Any]) -> InboundMessage | None:
        kind = event.get("kind")
        if kind == "device_appeared":
            title, notice = "New network device", NOTICE
        elif kind == "device_returned" and self.include_returns:
            title, notice = "Device returned", RETURN_NOTICE
        else:
            return None
        device = event["device"]
        # The local silent note may show the name. Tasks only get opted-in fields.
        name = summary(str(device.get("name") or device.get("model") or ""), limit=80)
        metadata = {}
        labels: dict[str, Any] = {}
        if self.share_model:
            labels = {
                key: summary(device[key], limit=64)
                for key in ("manufacturer", "model")
                if isinstance(device.get(key), str) and device[key].strip()
            }
        if self.share_services and (services := _services(device)):
            labels["services"] = services
        if labels:
            metadata["device_labels"] = json.dumps(labels, ensure_ascii=False)
        return InboundMessage(
            channel_id=SOURCE,
            sender_id=SOURCE,
            content=TextContent(body=f"{title} · {name}" if name else notice),
            report=EventReport(source=SOURCE, kind=kind),
            metadata=metadata,
        )
