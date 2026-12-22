"""Connect a host-selected routing provider to a private conversation."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from roomkit_assistant.cards.route.estimate import route_card
from roomkit_assistant.cards.route.model import Route

logger = logging.getLogger(__name__)

NAME = "get_route"
PROVIDERS = (("osrm", "OSRM (Photon)"), ("graphhopper", "GraphHopper"))


def route_backend(settings: dict[str, Any]) -> Any:
    """Only the host can choose the provider or set credentials."""
    from roomkit_tools.maps import GraphHopper, Osrm

    provider = settings.get("route_provider") or "osrm"
    if provider == "osrm":
        return Osrm()
    if provider == "graphhopper":
        key = str(settings.get("graphhopper_api_key") or "").strip()
        if not key:
            raise ValueError(
                "GraphHopper needs an API key in Tools & Skills → Built-in tools → Maps."
            )
        return GraphHopper(api_key=key)
    raise ValueError("Choose a route provider in Tools & Skills → Built-in tools → Maps.")


class RouteTools:
    def __init__(self, adapter: Any, display: Callable[[Route], None]) -> None:
        self._adapter = adapter
        self._display = display
        self._sequence = 0
        self._last_places: tuple[str, str] | None = None

    @classmethod
    def create(cls, settings: dict, display: Callable[[Route], None]) -> RouteTools | None:
        try:
            from roomkit_tools import RouteTool
            from roomkit_tools.roomkit import GetRoute
        except ImportError:
            return None  # Older packages support manual route summaries.
        return cls(GetRoute(RouteTool(backend=route_backend(settings))), display)

    def definition(self, *, cards: bool) -> dict:
        definition = self._adapter.definition
        schema = definition["parameters"]
        schema["properties"]["mode"].update(type="string", enum=["driving", "walking", "cycling"])
        hint = " Use get_route directly instead of searching the web."
        if cards:
            hint += " The app displays the result automatically. Do not call show_card."
        return {
            "type": "function",
            "name": NAME,
            "description": definition["description"] + hint,
            "parameters": schema,
        }

    async def call(self, name: str, arguments: dict) -> str:
        from roomkit.core.exceptions import ToolFailedError, ToolRefusedError

        self._sequence += 1
        sequence = self._sequence
        args = dict(arguments)
        if args.get("mode") in ("", None):
            args.pop("mode", None)
        if (
            self._last_places
            and args.get("mode")
            and not args.get("origin")
            and not args.get("destination")
        ):
            args["origin"], args["destination"] = self._last_places
        if not args.get("origin") or not args.get("destination"):
            return '{"error":"Ask for both the starting place and destination before routing."}'
        try:
            text = await self._adapter.handler(name, args)
        except ToolRefusedError as exc:
            return json.dumps(
                {"error": str(exc), "instruction": "Ask for clarification before retrying."}
            )
        except ToolFailedError:
            return '{"error":"Route unavailable. Do not retry or invent a duration."}'
        if sequence == self._sequence:
            self._last_places = args["origin"], args["destination"]
            try:
                card = route_card(json.loads(text))
            except (KeyError, TypeError, ValueError, OverflowError):
                logger.warning("Route result could not be displayed")
            else:
                self._display(card)
        return str(text)
