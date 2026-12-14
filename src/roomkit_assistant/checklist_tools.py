"""Connect a conversation's local list to RoomKit, storage and the display."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

from roomkit_assistant.cards.checklist.model import ManagedChecklist
from roomkit_assistant.cards.schema import Row

logger = logging.getLogger(__name__)

NAME = "manage_checklist"
ACTIONS = ("create", "status", "show", "add", "remove", "check", "uncheck")


class ChecklistTools:
    """Serialize voice and touch through the same tool, scoped to one room."""

    def __init__(
        self,
        adapter: Any,
        active: Callable[[], bool],
        save: Callable[[dict], None],
        display: Callable[[ManagedChecklist | None], dict],
    ) -> None:
        self._adapter = adapter
        self._active = active
        self._save = save
        self._display = display
        self._lock = asyncio.Lock()

    @classmethod
    def create(
        cls,
        initial: dict | None,
        active: Callable[[], bool],
        save: Callable[[dict], None],
        display: Callable[[ManagedChecklist | None], dict],
    ) -> ChecklistTools | None:
        try:
            from roomkit_tools import ChecklistTool, InvalidInputError
            from roomkit_tools.roomkit import ManageChecklist
        except ImportError:
            return None  # Older roomkit-tools packages support display only.
        try:
            tool = ChecklistTool(initial=initial)
        except (InvalidInputError, ValueError, TypeError):
            logger.warning("Could not restore the saved checklist")
            tool = ChecklistTool()
        return cls(ManageChecklist(tool), active, save, display)

    def definition(self, *, cards: bool) -> dict:
        definition = self._adapter.definition
        schema = definition["parameters"]
        # Voice providers can reject nullable unions. Omit unused arguments.
        for field in schema["properties"].values():
            if isinstance(field["type"], list):
                field["type"] = next(t for t in field["type"] if t != "null")
        schema["properties"]["action"]["enum"] = list(ACTIONS)
        hint = (
            " Changes and show display the card automatically. Never call show_card for lists."
            if cards
            else " Cards are disabled. Answer with the list when asked to show it."
        )
        return {
            "type": "function",
            "name": NAME,
            "description": definition["description"] + hint,
            "parameters": schema,
        }

    async def toggle(self, label: str) -> None:
        """Resolve the current tick inside the lock, including rapid double taps."""
        async with self._lock:
            if not self._active():
                return
            current = json.loads(await self._adapter.handler(NAME, {"action": "status"}))
            for item in current["items"]:
                if item["label"] == label:
                    action = "uncheck" if item["checked"] else "check"
                    await self._apply({"action": action, "labels": [label]})
                    return

    async def call(self, name: str, arguments: dict) -> str:
        async with self._lock:
            return await self._apply(arguments)

    async def _apply(self, arguments: dict) -> str:
        from roomkit.core.exceptions import ToolRefusedError

        if not self._active():
            return '{"error":"Checklist unavailable in this conversation"}'
        try:
            text = await self._adapter.handler(NAME, arguments)
        except ToolRefusedError as exc:
            return json.dumps({"error": str(exc), "instruction": "Check status before retrying."})
        if not self._active():
            return '{"error":"Conversation changed"}'
        result = json.loads(text)
        action = arguments["action"]
        items = result["items"]
        if action not in ("status", "show") and result["changed"]:
            self._save({"title": result["title"], "items": items})
        card = None
        if action != "status":
            labels = arguments.get("labels") or []
            focus = None
            if labels and action in ("add", "check", "uncheck"):
                focus = next(
                    (
                        i
                        for i, item in enumerate(items)
                        if item["label"].casefold() == labels[-1].casefold()
                    ),
                    None,
                )
            card = ManagedChecklist(
                title=result["title"],
                items=[Row(label=item["label"]) for item in items],
                checked=frozenset(i for i, item in enumerate(items) if item["checked"]),
                focus=focus,
            )
        result.update(item_count=len(items), checked_count=sum(item["checked"] for item in items))
        result.update(self._display(card))
        return json.dumps(result)
