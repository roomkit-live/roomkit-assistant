"""One host-configured forecast service per private conversation."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from roomkit_assistant.cards.weather.model import Weather
from roomkit_assistant.cards.weather.reading import weather_card

logger = logging.getLogger(__name__)

NAME = "get_weather"
PROVIDERS = (("open-meteo", "Open-Meteo"), ("openweathermap", "OpenWeatherMap"))


def weather_backend(settings: dict[str, Any]) -> Any:
    """Build the selected roomkit-tools backend without doing network I/O."""
    from roomkit_tools.weather import OpenMeteo, OpenWeatherMap

    provider = settings.get("weather_provider") or "open-meteo"
    if provider == "open-meteo":
        return OpenMeteo()
    if provider == "openweathermap":
        key = str(settings.get("openweathermap_api_key") or "").strip()
        if not key:
            raise ValueError(
                "OpenWeatherMap needs an API key in Tools & Skills → Built-in tools → Weather."
            )
        return OpenWeatherMap(api_key=key)
    raise ValueError("Choose a weather provider in Tools & Skills → Built-in tools → Weather.")


def _requested_forecast(text: str) -> str:
    """Keep the selected local day and its hours in the spoken forecast.

    The card still receives the full outlook through structured content.
    """
    try:
        summary = json.loads(text)
        target = summary["target_date"]
        day = next(row for row in summary["daily"] if row["day"] == target)
        result = {
            "location": summary["location"],
            "target_date": target,
            "forecast": day,
            "provider": summary["provider"],
        }
    except (ValueError, KeyError, TypeError, StopIteration):
        return text
    hours = "hourly_time_c_condition_precipitation_percent"
    if hours in summary:
        result[hours] = summary[hours]
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))


class WeatherTools:
    def __init__(self, adapter: Any, display: Callable[[Weather], None]) -> None:
        self._adapter = adapter
        self._display = display
        self._sequence = 0
        self._last_location = ""
        self._last_language = ""

    @classmethod
    def create(cls, settings: dict, display: Callable[[Weather], None]) -> WeatherTools | None:
        try:
            from roomkit_tools import InvalidInputError, WeatherTool
            from roomkit_tools.roomkit import GetWeather
        except ImportError:
            # Earlier releases still provide the existing file/web/desktop tools.
            return None
        try:
            tool = WeatherTool(
                backend=weather_backend(settings),
                default_location=str(settings.get("weather_location") or "").strip() or None,
            )
        except (InvalidInputError, TypeError, RuntimeError) as exc:
            raise ValueError("Check the weather provider and default city in Tools.") from exc
        return cls(GetWeather(tool), display)

    def definition(self, *, cards: bool) -> dict:
        definition = self._adapter.definition
        # Some voice providers require one scalar type per optional property.
        properties = {}
        for key, field in definition["parameters"]["properties"].items():
            kind = field["type"]
            if isinstance(kind, list):
                kind = next(t for t in kind if t != "null")
            properties[key] = {**field, "type": kind}
        instruction = (
            " Use the user's language code. Reuse the city on follow-ups. "
            "For future days report the forecast for target_date in the city's local time."
        )
        if cards:
            instruction += (
                " The app displays the weather card automatically. Do not call show_card."
            )
        return {
            "type": "function",
            "name": NAME,
            "description": definition["description"] + instruction,
            "parameters": {"type": "object", "properties": properties},
        }

    async def call(self, name: str, arguments: dict) -> str:
        from roomkit.tools.context import ToolCallContext, current_tool_call, tool_turn_context

        self._sequence += 1
        sequence = self._sequence
        args = dict(arguments)
        if args.get("day_offset") and not args.get("location") and self._last_location:
            args["location"] = self._last_location
        if not args.get("language") and self._last_language:
            args["language"] = self._last_language
        call = current_tool_call()
        if call is None:
            call = ToolCallContext()
            with tool_turn_context(call=call):
                text = await self._adapter.handler(name, args)
        else:
            text = await self._adapter.handler(name, args)
        data = (call.structured_content or {}).get("data")
        if sequence == self._sequence and isinstance(data, dict):
            self._last_location = args.get("location") or ""
            self._last_language = args.get("language") or "en"
            try:
                card = weather_card(data, self._last_language)
            except (KeyError, TypeError, ValueError, StopIteration):
                # A display issue must not restart a completed network lookup.
                logger.warning("Weather result could not be shown as a card")
            else:
                self._display(card)
        return _requested_forecast(str(text)) if args.get("day_offset") else str(text)
