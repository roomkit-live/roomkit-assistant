"""A native A2UI surface scoped to one desktop conversation."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from roomkit_assistant.interactive_live import QUESTION_HINT, live_arguments, live_parameters
from roomkit_assistant.tool_catalog import VIEW_TOOLS

logger = logging.getLogger(__name__)


def _refusal_category(error: Exception) -> str:
    # Never put model-generated IDs, labels, user answers or raw errors in logs.
    message = str(error).removeprefix("Invalid input: ")
    for prefix, category in (
        ("Invalid UI arguments", "schema"),
        ("Invalid or reserved component ID", "id"),
        ("Component ", "label"),
        ("Use a local image key", "asset"),
        ("Provide 2 to 12", "choices"),
        ("Button fields", "bindings"),
        ("Missing component", "missing-node"),
        ("Unlinked component", "unlinked-node"),
        ("Stale UI revision", "revision"),
        ("View already open", "already-open"),
        ("No view open", "closed"),
    ):
        if message.startswith(prefix):
            return category
    return "invalid-input"


class InteractiveViews:
    def __init__(self, native: Any, *, gemini_live: bool = False) -> None:
        self._native = native
        self.gemini_live = gemini_live
        self._live_response: asyncio.Event | None = None
        self._spoken_response: asyncio.Event | None = None
        self._lock = asyncio.Lock()
        self._open_revision: int | None = None
        self._closed_by_user = False

    @classmethod
    def create(cls, *, gemini_live: bool = False) -> InteractiveViews | None:
        # Older roomkit-tools wheels can still run the rest of the assistant.
        import roomkit_tools

        session = getattr(roomkit_tools, "UiSession", None)
        return cls(session(uuid4().hex), gemini_live=gemini_live) if session is not None else None

    def definitions(self) -> list[dict]:
        tools = []
        for name in VIEW_TOOLS:
            spec = self._native.definition(name)
            parameters = spec["input_schema"]
            description = spec["description"]
            if self.gemini_live and name != "dismiss_ui":
                parameters = live_parameters(parameters)
                description = QUESTION_HINT + description
            tools.append(
                {
                    "type": "function",
                    "name": name,
                    "description": description,
                    "parameters": parameters,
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
                if self.gemini_live:
                    arguments = live_arguments(name, arguments)
                result = await self._native.call(name, arguments)
            except InvalidInputError as exc:
                category = _refusal_category(exc)
                logger.warning("%s refused (%s)", name, category)
                hint = ""
                if (
                    self.gemini_live
                    and category
                    in {
                        "schema",
                        "id",
                        "label",
                        "asset",
                        "bindings",
                        "missing-node",
                        "unlinked-node",
                    }
                    and name != "dismiss_ui"
                ):
                    hint = " For a choice, retry once with question and options. Omit components."
                raise ToolRefusedError(str(exc) + hint) from exc
            except LimitExceededError as exc:
                raise ToolFailedError(str(exc)) from exc
            self._open_revision = None if name == "dismiss_ui" else result["data"]["revision"]
            self._closed_by_user = False
            if not current():
                raise ToolRefusedError("Conversation ended.")
            try:
                present(result["data"])
            except Exception as exc:
                logger.warning("%s rendering failed (%s)", name, type(exc).__name__)
                raise
            self.finish_live_response()
            return str(result["text"])

    async def dismiss(self) -> None:
        """Close locally without a model call, even if a tool update was in flight."""
        async with self._lock:
            if self._open_revision is not None:
                await self._native.call("dismiss_ui", {"revision": self._open_revision})
                self._open_revision = None
                self._closed_by_user = True
                self.finish_live_response()

    async def reply(self, message: dict) -> str:
        async with self._lock:
            action = await self._native.accept_action(message)
            return "Form reply " + json.dumps(action, ensure_ascii=False, separators=(",", ":"))

    def finish_live_response(self) -> None:
        if self._live_response is not None:
            self._live_response.set()

    def live_speech(self, speaking: bool) -> None:
        # A click while the agent is still reading the previous page must
        # survive the end of that earlier utterance.
        if speaking:
            self._spoken_response = self._live_response
        elif self._spoken_response is not None:
            self._spoken_response.set()
            self._spoken_response = None

    async def send_live_reply(
        self, channel: Any, session: Any, text: str, sent: Callable[[], None]
    ) -> bool:
        # Injection only queues the turn. Keep the panel busy until a new view
        # arrives or the provider finishes a spoken answer without changing it.
        response = self._live_response = asyncio.Event()
        try:
            result = await channel.inject_text(session, text, role="user")
            if result is not None and result.status == "not_sent":
                return False
            sent()
            try:
                await asyncio.wait_for(response.wait(), timeout=30)
            except TimeoutError:
                pass  # Reveal the chat even if Live dropped the turn.
            return True
        finally:
            if self._live_response is response:
                self._live_response = None
