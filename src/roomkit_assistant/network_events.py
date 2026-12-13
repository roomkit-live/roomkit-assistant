"""Opt-in local device arrivals. Never forward an inventory or device instructions."""

from __future__ import annotations

import asyncio
import errno
import logging
import re
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

import roomkit_tools
from roomkit.models import EventReport, InboundMessage, TextContent
from roomkit.sources import SourceProvider
from roomkit_tools import ToolIOError, reported_events

from roomkit_assistant.desktop_events import summary

SETTING = "network_events"
SOURCE = "network-arrivals"
NOTICE = "A new device appeared on your local network."
RETURN_NOTICE = "A device returned to your local network."
_stream = getattr(roomkit_tools, "NetworkEventSource", None)
logger = logging.getLogger(__name__)
_INITIAL_RETRY = 5
_MAX_RETRY = 60

_THREAD_LABELS = {
    "_meshcop._udp": "Thread border router (smart home)",
    "_trel._udp": "Thread radio link (smart home)",
}


def available() -> bool:
    return _stream is not None


def _network_hint(code: int | None) -> str:
    if code in (errno.EACCES, errno.EPERM):
        problem = "Network access was denied."
    elif code in (errno.ENETDOWN, errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EADDRNOTAVAIL):
        problem = "Cannot reach the local network."
    else:
        problem = "Device discovery is unavailable."
    if sys.platform == "darwin":
        return (
            f"{problem} Check Wi-Fi or Ethernet and Privacy & Security → Local Network. Retrying…"
        )
    return f"{problem} Check your connection and local network permissions. Retrying…"


async def _open_network(
    create: Callable[[], Awaitable[Any]], notify: Callable[[str, str], None] | None
) -> Any:
    """Stay CONNECTING until a real baseline exists. Detach cancels this wait."""
    delay = _INITIAL_RETRY
    warned = False
    previous = None
    while True:
        try:
            stream = await create()
        except ToolIOError as exc:
            # Older wheels expose only the exception type. Never log arbitrary
            # exception contents or send diagnostics through the event channel.
            code = getattr(exc, "errno", None)
            if not warned or previous != code:
                reason = (
                    errno.errorcode.get(code, "unknown") if isinstance(code, int) else "unknown"
                )
                logger.warning(
                    "Device discovery unavailable (%s, errno=%s). Retrying in %ds",
                    reason,
                    code,
                    delay,
                )
            if not warned and notify is not None:
                notify("Local network", _network_hint(code))
            warned = True
            previous = code
            await asyncio.sleep(delay)
            delay = min(delay * 2, _MAX_RETRY)
        else:
            logger.info(
                "Device discovery %s with a fresh baseline", "resumed" if warned else "ready"
            )
            return stream


def _services(device: dict[str, Any]) -> list[str]:
    """Prefer well-known service labels. Fall back to a DNS-SD type, never an instance."""
    services: list[str] = []
    for service in device.get("services") or ():
        kind = service.get("kind") or ""
        label = _THREAD_LABELS.get(kind.lower()) or service.get("label")
        if not label:
            if not re.fullmatch(r"_[a-zA-Z0-9-]{1,63}\._(?:tcp|udp)", kind):
                continue
            label = kind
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

    def __call__(self, *, notify: Callable[[str, str], None] | None = None) -> SourceProvider:
        if _stream is None:
            raise RuntimeError("Network observations are unavailable")
        return reported_events(
            SOURCE, partial(_open_network, _stream.create, notify), to_message=self._arrival
        )

    def task_summary(self, labels: dict[str, Any]) -> str:
        """Explain the selected clues, including why a task got only an alert."""
        parts = [labels[key] for key in ("manufacturer", "model") if labels.get(key)]
        if services := labels.get("services"):
            parts.append("Services · " + ", ".join(services))
        if parts:
            return " · ".join(parts)
        if self.share_model and self.share_services:
            return "No make, model or services announced."
        if self.share_model:
            return "No make or model announced. Service sharing is off."
        if self.share_services:
            return "No services announced. Make and model sharing is off."
        return "Alert only. Device sharing is off for this rule."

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
        labels: dict[str, Any] = {}
        if self.share_model:
            labels = {
                key: summary(device[key], limit=64)
                for key in ("manufacturer", "model")
                if isinstance(device.get(key), str) and device[key].strip()
            }
        if self.share_services and (services := _services(device)):
            labels["services"] = services
        return InboundMessage(
            channel_id=SOURCE,
            sender_id=SOURCE,
            content=TextContent(body=f"{title} · {name}" if name else notice),
            report=EventReport(source=SOURCE, kind=kind),
            metadata={"device_labels": labels} if labels else {},
        )
