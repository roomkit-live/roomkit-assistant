"""Conditions and a pair of optional forecast strips in a single unit."""

from typing import Annotated, Literal

from pydantic import Field, PrivateAttr

from roomkit_assistant.cards.schema import Data, Label, Snapshot

type Sky = Literal["sun", "moon", "cloud", "partly_cloudy", "rain", "snow", "storm", "fog"]
type Temperature = Annotated[float, Field(ge=-200, le=200)]


class Forecast(Data):
    label: Label
    temperature: Temperature
    low: Temperature | None = None
    icon: Sky | None = None


class Weather(Snapshot):
    kind = "weather"
    _language: str = PrivateAttr(default="en")

    def apparent(self) -> str:
        label = "Ressenti" if self._language == "fr" else "Feels like"
        return f"{label} {round(self.feels_like)}°" if self.feels_like is not None else ""

    usage = (
        "location (use this instead of title), period, temperature, unit, condition; "
        "optional feels_like, icon, hourly, "
        "daily (temperature is high). Prefer get_weather, which shows the card itself."
    )
    location: Label
    period: Label
    temperature: Temperature
    unit: Literal["C", "F"]
    condition: Label
    feels_like: Temperature | None = None
    icon: Sky | None = None
    hourly: list[Forecast] = Field(default_factory=list, max_length=24)
    daily: list[Forecast] = Field(default_factory=list, max_length=10)
