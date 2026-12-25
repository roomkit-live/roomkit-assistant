"""Typing, reactions and read receipts scoped to the current authorized WhatsApp message."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from roomkit.models import InboundMessage, ProviderResult

logger = logging.getLogger(__name__)
_REFRESH_SECONDS = 4.0
_EYES_SECONDS = 5.0


def _rejected(receipt: ProviderResult | None) -> bool:
    return receipt is not None and not receipt.success and receipt.error != "whatsapp_unconfirmed"


async def mark_read(source: Any, message: InboundMessage) -> None:
    """Show the sender that a dedicated assistant took up this message.

    Never call it for a personal account. It would clear the owner's unread badge.
    """
    if not callable(getattr(source, "mark_read", None)):
        return
    try:
        async with asyncio.timeout(0.75):
            status = await source.mark_read(message)
    except Exception:
        # A missing receipt must not hold back the reply. Keep the payload out of the log.
        status = "failed"
    if status != "sent":
        logger.info("WhatsApp read receipt not sent")


@dataclass
class Activity:
    source: Any
    recipient: str
    note_id: str | None
    allowed: Callable[[], bool]
    group_message: InboundMessage | None = None
    typing_enabled: bool = True
    private_message: InboundMessage | None = None
    _chosen: bool = field(default=False, init=False)
    _temporary: bool = field(default=False, init=False)
    _recording: bool = field(default=False, init=False)

    async def recording(self) -> None:
        """Switch the current indicator during synthesis. The normal pause clears it."""
        if (
            self.typing_enabled
            and self.allowed()
            and callable(getattr(self.source, "send_typing", None))
            and callable(getattr(self.source, "send_recording", None))
        ):
            self._recording = True
            await self._typing(True)

    async def _typing(self, active: bool) -> str:
        if not callable(getattr(self.source, "send_typing", None)):
            return "unsupported"
        try:
            async with asyncio.timeout(0.75):
                if self._recording:
                    result = await self.source.send_recording(self.recipient, is_recording=active)
                else:
                    result = await self.source.send_typing(self.recipient, is_typing=active)
            # Older providers return None. Never log a provider exception or payload.
            if result in (
                "sent",
                "timeout",
                "unavailable",
                "stopping",
                "send_failed",
                "unconfirmed",
            ):
                return str(result)
            return "unknown"
        except TimeoutError:
            return "timeout"
        except Exception:
            return "failed"

    async def _react(self, emoji: str, timeout: float) -> ProviderResult | None:
        if not self.allowed():
            return None
        try:
            async with asyncio.timeout(timeout):
                if self.group_message is not None:
                    receipt: ProviderResult = await self.source.react_to_group(
                        self.group_message, emoji
                    )
                elif self.private_message is not None:
                    receipt = await self.source.react_to_private(self.private_message, emoji)
                elif self.note_id:
                    receipt = await self.source.react_to_self(self.note_id, emoji)
                else:
                    return None
                return receipt
        except Exception:
            return None

    async def choose(self, emoji: str) -> ProviderResult | None:
        """A deliberate reaction owns the slot, including a deliberate pair of eyes."""
        self._chosen = True
        if self._temporary and emoji == "👀":
            self._temporary = False
            return None
        temporary, self._temporary = self._temporary, False
        receipt = await self._react(emoji, 3)
        # If the replacement was rejected, the temporary eyes still need
        # cleanup. A lost ACK must never cause us to erase a deliberate choice.
        if temporary and _rejected(receipt):
            self._temporary = True
        return receipt

    async def _eyes(self) -> None:
        await asyncio.sleep(_EYES_SECONDS)
        if self._chosen or not self.allowed():
            return
        # Mark before awaiting the ACK. Cancellation after the write can still
        # leave a reaction on the phone, so cleanup must cover that case too.
        self._temporary = True
        receipt = await self._react("👀", 1.5)
        if _rejected(receipt):
            self._temporary = False

    @asynccontextmanager
    async def show(self) -> AsyncIterator[Callable[[], Awaitable[None]]]:
        """Pause before sending the reply, then clear temporary eyes after delivery."""
        scope = "group" if self.recipient.endswith("@g.us") else "private"
        start = asyncio.get_running_loop().time()
        initial = "cancelled"
        paused: str | None = None
        refreshes = written = 0
        tasks: list[asyncio.Task[None]] = []

        async def write(active: bool) -> str:
            status = await self._typing(active)
            logger.info(
                "WhatsApp %s typing (local write) state=%s result=%s elapsed_ms=%d",
                scope,
                ("recording" if self._recording else "composing") if active else "paused",
                status,
                (asyncio.get_running_loop().time() - start) * 1000,
            )
            return status

        async def refresh() -> None:
            nonlocal refreshes, written
            while True:
                await asyncio.sleep(_REFRESH_SECONDS)
                if not self.allowed():
                    return
                refreshes += 1
                if await write(True) == "sent":
                    written += 1

        async def pause() -> None:
            nonlocal paused
            if paused is not None:
                return
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            paused = await write(False) if initial != "disabled" else "disabled"

        if (
            (
                self.group_message is not None
                and callable(getattr(self.source, "react_to_group", None))
            )
            or (
                self.private_message is not None
                and callable(getattr(self.source, "react_to_private", None))
            )
            or (self.note_id and callable(getattr(self.source, "react_to_self", None)))
        ):
            tasks.append(asyncio.create_task(self._eyes()))
        try:
            if (
                self.typing_enabled
                and self.allowed()
                and callable(getattr(self.source, "send_typing", None))
            ):
                initial = await write(True)
                tasks.append(asyncio.create_task(refresh()))
            else:
                initial = "disabled"
            yield pause
        finally:
            await pause()
            cleanup = "none"
            if self._temporary:
                receipt = await self._react("", 1.5)
                cleanup = "removed" if receipt and receipt.success else "unconfirmed"
            logger.info(
                "WhatsApp %s typing (local write) start=%s renewals=%d/%d pause=%s "
                "elapsed_ms=%d temporary_reaction=%s",
                scope,
                initial,
                written,
                refreshes,
                paused,
                (asyncio.get_running_loop().time() - start) * 1000,
                cleanup,
            )
