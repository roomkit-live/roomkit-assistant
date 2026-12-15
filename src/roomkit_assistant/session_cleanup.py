"""Ordered release of independent resources, including partially opened sessions."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from contextlib import contextmanager

logger = logging.getLogger(__name__)


class SessionCleanup:
    """Finish independent steps before reporting failures or propagating cancellation."""

    def __init__(self) -> None:
        self.failures: list[str] = []
        self.cancelled: asyncio.CancelledError | None = None

    @contextmanager
    def step(self, resource: str) -> Iterator[None]:
        try:
            yield
        except asyncio.CancelledError as exc:
            self.cancelled = exc
        except Exception as exc:
            self.failures.append(f"{resource} ({type(exc).__name__})")

    def finish(self) -> None:
        if self.failures:
            logger.warning("Incomplete session cleanup: %s", ", ".join(self.failures))
        if self.cancelled is not None:
            raise self.cancelled
