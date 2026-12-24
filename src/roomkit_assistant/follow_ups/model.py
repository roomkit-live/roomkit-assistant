"""A skill describes what to measure. Only the host owns timing and decisions."""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from typing import Any, Literal, Self
from urllib.parse import parse_qsl, urlsplit

from pydantic import AliasChoices, AwareDatetime, Field, HttpUrl, field_validator, model_validator

from roomkit_assistant.agent_profiles import CONVERSATION
from roomkit_assistant.cards.schema import Data, Detail, Label
from roomkit_assistant.follow_ups import stock

# Search providers can append attribution to otherwise direct links. Only
# discard known trackers. Any other parameter could select a different offer.
_TRACKING_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_content",
        "utm_term",
        "utm_id",
        "utm_source_platform",
        "utm_creative_format",
        "utm_marketing_tactic",
        "gclid",
        "fbclid",
        "msclkid",
    }
)

COMPARISONS = {
    "below": "<",
    "at_most": "≤",
    "above": ">",
    "changed": "Changes from",
    "at_least": "≥",
}
WEATHER_UNITS = {
    "temperature_c": "°C",
    "humidity_percent": "%",
    "wind_kph": "km/h",
    "precipitation_mm": "mm",
}


def _number(value: float) -> str:
    return str(value).removesuffix(".0")


class Proposal(Data):
    title: Label
    resource: str = Field(
        min_length=1,
        max_length=2048,
        validation_alias=AliasChoices("resource", "url"),
        serialization_alias="url",
    )
    measure: Detail
    reading_unit: Label
    comparison: Literal["below", "at_most", "above", "at_least", "changed"]
    threshold: float
    every_minutes: int = Field(default=1440, ge=1, le=10080)
    duration_days: int = Field(default=7, ge=1, le=90)

    backend: Literal[
        "web", "weather:open-meteo", "weather:openweathermap", "stock:twelve-data"
    ] = "web"

    @field_validator("title", "measure", "reading_unit", "resource")
    @classmethod
    def plain_text(cls, text: str) -> str:
        if any(unicodedata.category(char) in ("Cc", "Cf") for char in text):
            raise ValueError("Use plain text without control characters.")
        return text

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        if self.backend == "web":
            object.__setattr__(self, "resource", self.public_page(self.resource))
        elif self.backend == stock.BACKEND:
            part = r"[A-Z0-9][A-Z0-9.-]{0,23}"
            if (
                not re.fullmatch(f"{part}:{part}", self.resource)
                or self.measure != "price"
                or not re.fullmatch("[A-Z]{3}", self.reading_unit)
                or self.threshold <= 0
            ):
                raise ValueError("Use SYMBOL:EXCHANGE, price and the listing currency.")
        elif (
            WEATHER_UNITS.get(self.measure) != self.reading_unit
            or len(self.resource) > 96
            or not self.resource.strip()
            or any(c in self.resource for c in "/?#@")
        ):
            raise ValueError("Use a city and a supported weather quantity and unit.")
        return self

    @staticmethod
    def public_page(raw: str) -> str:
        # WebFetch also checks the resolved addresses on every request.
        url = HttpUrl(raw)
        host = (url.host or "").strip("[]").rstrip(".")
        if (
            url.scheme != "https"
            or url.username is not None
            or url.password is not None
            or url.fragment is not None
            or host.endswith(".localhost")
            or "." not in host
            or "\\" in raw
            or any(ord(c) < 32 for c in raw)
        ):
            raise ValueError("Use a public HTTPS page without credentials or a fragment.")
        params = parse_qsl(url.query or "", keep_blank_values=True)
        if any(name.lower() not in _TRACKING_PARAMS for name, _ in params):
            raise ValueError("Use a direct public link. Only tracking parameters can be removed.")
        try:
            address = ip_address(host)
        except ValueError:
            pass
        else:
            if not address.is_global:
                raise ValueError("A public page is required.")
        return str(url).partition("?")[0]

    @property
    def host(self) -> str:
        if self.backend != "web":
            return f"{self.resource} · {self.provider}"
        return urlsplit(self.resource).netloc

    @property
    def provider(self) -> str:
        return {
            stock.BACKEND: stock.LABEL,
            "weather:open-meteo": "Open-Meteo",
            "weather:openweathermap": "OpenWeatherMap",
        }.get(self.backend, "Web")

    @property
    def measurement(self) -> str:
        if self.backend == "web":
            return self.measure
        if self.backend == stock.BACKEND:
            return "Share price"
        return {
            "temperature_c": "Temperature",
            "humidity_percent": "Humidity",
            "wind_kph": "Wind speed",
            "precipitation_mm": "Precipitation",
        }[self.measure]

    @property
    def key(self) -> str:
        # A renamed card must not create another subscription.
        # Web watches retain the original on-disk key and URL spelling.
        excluded = {"title", "source"}
        if self.backend == "web":
            excluded.add("backend")
        raw = self.model_dump_json(exclude=excluded, by_alias=True)
        return hashlib.sha256(raw.encode()).hexdigest()

    @property
    def target(self) -> str:
        sign = COMPARISONS[self.comparison]
        return f"{sign} {_number(self.threshold)} {self.reading_unit}"

    @property
    def cadence(self) -> str:
        return f"{self.interval} · {self.duration_days} day{'s' if self.duration_days > 1 else ''}"

    @property
    def interval(self) -> str:
        minutes = self.every_minutes
        period = f"{minutes // 60} h" if minutes % 60 == 0 else f"{minutes} min"
        return f"Every {period}"

    @property
    def planned_checks(self) -> int:
        return math.ceil(self.duration_days * 1440 / self.every_minutes)


class Attempt(Data):
    checked: AwareDatetime
    value: float | None
    problem: str

    def label(self, unit: str) -> str:
        stamp = self.checked.astimezone().strftime("%b %d, %H:%M")
        value = f"{_number(self.value)} {unit}" if self.value is not None else self.problem
        return f"{stamp}  ·  {value}"


def watch_key(proposal: Proposal, profile_id: str) -> str:
    """One subscription per rule and agent. The Conversation agent keeps the original IDs."""
    if profile_id == CONVERSATION:
        return proposal.key
    return hashlib.sha256(f"{profile_id}:{proposal.key}".encode()).hexdigest()


class FollowUp(Data):
    proposal: Proposal
    watch_id: str = Field(default="", pattern=r"^[0-9a-f]{64}$")
    # The agent that created it: its tools decide whether the checks go on.
    profile_id: str = CONVERSATION
    history: tuple[Attempt, ...] = Field(default=(), max_length=32)
    state: Literal["active", "paused", "matched", "expired"] = "active"
    started: AwareDatetime
    due: AwareDatetime | None
    checked: AwareDatetime | None = None
    value: float | None = None
    problem: str = ""

    @property
    def expires(self) -> datetime:
        return self.started + timedelta(days=self.proposal.duration_days)

    @property
    def reading(self) -> str:
        if self.problem:
            return self.problem
        if self.value is None:
            return "Awaiting first check"
        value = _number(self.value)
        if self.state == "matched" and self.proposal.comparison == "changed":
            value = f"{_number(self.proposal.threshold)} → {value}"
        return f"{value} {self.proposal.reading_unit}"

    @model_validator(mode="after")
    def restore_attempt(self) -> Self:
        if not self.watch_id:
            object.__setattr__(self, "watch_id", watch_key(self.proposal, self.profile_id))
        # Old records kept only the most recent attempt.
        if self.checked and not self.history:
            attempt = Attempt(checked=self.checked, value=self.value, problem=self.problem)
            object.__setattr__(self, "history", (attempt,))
        return self

    @classmethod
    def from_snapshot(cls, data: dict[str, Any], profile_id: str = CONVERSATION) -> Self:
        record = {**data, "profile_id": profile_id}
        return cls.model_validate_json(json.dumps(record, allow_nan=False))

    def record(self) -> str:
        """As saved. A version without agents reads those of Conversation and skips the rest."""
        default = self.profile_id == CONVERSATION
        return self.model_dump_json(exclude={"profile_id"} if default else None)

    def snapshot(self) -> dict[str, Any]:
        """The roomkit-tools record, which knows nothing of the app's agents."""
        excluded = {"profile_id"} if self.history else {"profile_id", "history"}
        return self.model_dump(mode="json", exclude=excluded)

    @property
    def checking(self) -> bool:
        return bool(
            self.state == "active" and self.due and self.due <= datetime.now(UTC) < self.expires
        )

    @property
    def next_label(self) -> str:
        if self.checking:
            return "Checking…"
        if self.due and self.due < self.expires:
            return f"Next check  ·  {self.due.astimezone():%b %d, %H:%M}"
        return (
            f"Ends  ·  {self.expires.astimezone():%b %d, %H:%M}"
            if self.state in ("active", "paused")
            else self.state.capitalize()
        )
