"""Bind one cooking guide to the active conversation and its local card."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from roomkit_assistant.cards.recipe.model import ManagedRecipe
from roomkit_assistant.cards.tools import CardCommand

NAME = "manage_recipe"
ACTIONS = ("create", "status", "show", "ingredients", "resume", "next", "previous", "go_to")
_UNAVAILABLE = '{"error":"Recipe unavailable in this conversation","retryable":false}'


class CardRecipeBackend:
    """Read the current position after taps, dismissal or expiry without a second cache."""

    def __init__(
        self, control: Callable[[CardCommand], dict], display: Callable[[ManagedRecipe], None]
    ) -> None:
        self._control = control
        self._display = display

    def load(self) -> dict | None:
        return self._control(CardCommand("recipe", "read")).get("recipe")

    def save(self, recipe: dict) -> None:
        self._display(ManagedRecipe.model_validate(recipe))

    def visibility(self, *, reveal: bool) -> dict:
        return self._control(CardCommand("recipe", "reopen" if reveal else "status"))


def _tool_arguments(arguments: dict) -> dict:
    """Drop unused placeholders from providers that populate the entire schema."""
    args = arguments.copy()
    action = args.get("action")
    if action != "go_to":
        args.pop("step", None)
    if action != "create":
        for key in ("title", "ingredients", "steps", "servings"):
            args.pop(key, None)
    elif args.get("servings") in (0, ""):
        args.pop("servings")
    return args


class RecipeTools:
    def __init__(
        self, adapter: Any, active: Callable[[], bool], card: CardRecipeBackend | None
    ) -> None:
        self._adapter = adapter
        self._active = active
        self._card = card

    @classmethod
    def create(
        cls, active: Callable[[], bool], card: CardRecipeBackend | None
    ) -> RecipeTools | None:
        try:
            from roomkit_tools.recipe import MemoryRecipeBackend, RecipeTool
            from roomkit_tools.roomkit import ManageRecipe
        except ImportError:
            return None  # Older installations can still display a static recipe.
        tool = RecipeTool(backend=card or MemoryRecipeBackend())
        return cls(ManageRecipe(tool), active, card)

    def definition(self) -> dict:
        definition = self._adapter.definition
        schema = definition["parameters"]
        fields = schema["properties"]
        for field in fields.values():
            if isinstance(field["type"], list):
                field["type"] = next(t for t in field["type"] if t != "null")
        fields["action"]["enum"] = list(ACTIONS)
        fields["servings"]["maximum"] = 1000
        fields["servings"]["description"] = "Servings for create only. Omit or use 0 if unknown."
        hint = (
            " The card updates automatically. For a missing card, check status first."
            " Never use show_card for a recipe."
            if self._card
            else " No display. Answer with the requested content."
        )
        return {
            "type": "function",
            "name": NAME,
            "description": (
                "Use for every recipe request. For a suggestion, call create before answering "
                "even when the user did not ask for a card. Follow the returned step. "
                + definition["description"]
                + hint
            ),
            "parameters": schema,
        }

    async def call(self, name: str, arguments: dict) -> str:
        from roomkit.core.exceptions import ToolRefusedError

        if not self._active():
            return _UNAVAILABLE
        try:
            args = _tool_arguments(arguments)
            # A spoken suggestion may have bypassed the backend entirely.
            # An empty display is a valid status, so the model can recover.
            if self._card and args == {"action": "status"}:
                display = self._card.visibility(reveal=False)
                if display["display"] == "missing":
                    return json.dumps(
                        {
                            **display,
                            "instruction": (
                                "No card yet. If asked to show the recipe just discussed, "
                                "use create once with that recipe. Ask for any missing details."
                            ),
                        }
                    )
            text = await self._adapter.handler(name, args)
            if not self._active():
                return _UNAVAILABLE
            action = arguments["action"]
            state = json.loads(text)
            display = (
                self._card.visibility(reveal=action != "status")
                if self._card
                else {"display": "disabled", "visible": False}
            )
        except ToolRefusedError as exc:
            return json.dumps(
                {
                    "error": str(exc),
                    "retryable": False,
                    "instruction": "Stop for this turn. Ask for missing details.",
                }
            )
        except ValueError:
            return _UNAVAILABLE

        steps = state.pop("steps")
        step = state["step"]
        if action in ("create", "status", "show"):
            state["steps"] = steps
        return json.dumps(
            {
                **state,
                "step_count": len(steps),
                "current_step": steps[step - 1],
                "last_step": step == len(steps),
                **display,
            },
            ensure_ascii=False,
        )
