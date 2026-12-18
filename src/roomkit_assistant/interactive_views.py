"""A native A2UI surface scoped to one desktop conversation."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from roomkit_assistant.tool_catalog import VIEW_TOOLS


class InteractiveViews:
    def __init__(self, native: Any) -> None:
        self._native = native
        self._lock = asyncio.Lock()
        self._open_revision: int | None = None
        self._closed_by_user = False

    @classmethod
    def create(cls) -> InteractiveViews | None:
        # Older roomkit-tools wheels can still run the rest of the assistant.
        import roomkit_tools

        session = getattr(roomkit_tools, "UiSession", None)
        return cls(session(uuid4().hex)) if session is not None else None

    def definitions(self) -> list[dict]:
        tools = []
        for name in VIEW_TOOLS:
            spec = self._native.definition(name)
            tools.append(
                {
                    "type": "function",
                    "name": name,
                    "description": spec["description"],
                    "parameters": spec["input_schema"],
                    "changes_state": True,
                }
            )
        return tools

    async def call(
        self,
        name: str,
        arguments: dict,
        current: Callable[[], bool],
        present: Callable[[dict], None],
    ) -> str:
        """Acknowledge rendering immediately. User actions arrive in a separate turn."""
        from roomkit.core.exceptions import ToolFailedError, ToolRefusedError
        from roomkit_tools import InvalidInputError, LimitExceededError

        async with self._lock:
            if not current():
                raise ToolRefusedError("View unavailable in this conversation.")
            if self._closed_by_user and name != "show_ui":
                if name == "dismiss_ui":
                    return "UI already closed."
                raise ToolRefusedError(
                    "The user closed the view. Only use show_ui if they ask for a new view."
                )
            try:
                result = await self._native.call(name, arguments)
            except InvalidInputError as exc:
                raise ToolRefusedError(str(exc)) from exc
            except LimitExceededError as exc:
                raise ToolFailedError(str(exc)) from exc
            self._open_revision = None if name == "dismiss_ui" else result["data"]["revision"]
            self._closed_by_user = False
            if not current():
                raise ToolRefusedError("Conversation ended.")
            present(result["data"])
            return str(result["text"])

    async def dismiss(self) -> None:
        """Close locally without a model call, even if a tool update was in flight."""
        async with self._lock:
            if self._open_revision is not None:
                await self._native.call("dismiss_ui", {"revision": self._open_revision})
                self._open_revision = None
                self._closed_by_user = True

    async def reply(self, message: dict) -> str:
        async with self._lock:
            action = await self._native.accept_action(message)
            return "Form reply " + json.dumps(action, ensure_ascii=False, separators=(",", ":"))
