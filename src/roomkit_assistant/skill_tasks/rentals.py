"""Reviewable rental requirements and deterministic matching of public listings."""

from __future__ import annotations

import re
from decimal import Decimal
from urllib.parse import parse_qsl, urlencode, urlsplit

from pydantic import Field, field_validator

from roomkit_assistant.cards.schema import Data, Detail, Label
from roomkit_assistant.follow_ups.reading import quoted_number

SKILL = "rental-watch"


class Criteria(Data):
    city: Label
    region: Label
    currency: str = Field(pattern="^[A-Z]{3}$")
    monthly_limit: int = Field(gt=0, le=100_000_000)
    minimum_size: float = Field(gt=0, le=100, description="Local room count, e.g. 5.5 for 5½.")
    pets_required: bool
    unfurnished_required: bool
    included_costs: list[Label] = Field(
        max_length=8, description="Utilities to include in the ceiling."
    )
    query: Detail = Field(
        description="Public rental search query in the local language. No personal details."
    )

    @property
    def budget(self) -> str:
        size = f"{self.minimum_size:g}"
        if size.endswith(".5"):
            size = size[:-2] + "½"
        return f"{size}+ rooms · ≤ {self.monthly_limit} {self.currency}/month"

    @property
    def target(self) -> str:
        return f"{self.city}, {self.region} · {self.budget}"

    @property
    def policies(self) -> list[str]:
        conditions = []
        if self.pets_required:
            conditions.append("Pets allowed")
        if self.unfurnished_required:
            conditions.append("Unfurnished")
        return conditions

    @property
    def details(self) -> str:
        return " · ".join(["All mandatory fees", *self.included_costs, *self.policies])


def canonical(url: str) -> str:
    """Keep listing-specific parameters but discard tracking and fragment variants."""
    if not url or len(url) > 2048 or "\\" in url or any(c.isspace() or ord(c) < 32 for c in url):
        raise ValueError("Invalid page URL")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
        raise ValueError("Expected a public HTTPS page")
    excluded = {"fbclid", "gclid", "msclkid"}
    args = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in excluded
    ]
    return parsed._replace(
        netloc=parsed.netloc.lower(), query=urlencode(args), fragment=""
    ).geturl()


class Match(Data):
    url: str
    total: Decimal = Field(gt=0, decimal_places=2)
    currency: str = Field(pattern="^[A-Z]{3}$")

    @field_validator("url")
    @classmethod
    def validate_link(cls, value: str) -> str:
        return canonical(value)

    @property
    def label(self) -> str:
        return f"{self.total.normalize():f} {self.currency}/month · {urlsplit(self.url).hostname}"


class Charge(Data):
    amount: float = Field(gt=0, le=100_000_000)
    quote: Detail

    def verified(self, page: str) -> Decimal | None:
        value = quoted_number(page, self.quote, self.amount)
        if value is None:
            return None
        number = Decimal(str(value))
        return number if number == number.quantize(Decimal("0.01")) else None


class Listing(Data):
    """Single listing extracted from one fetched page. URLs never come from a model."""

    city: Label
    region: Label
    currency: Label
    size: float
    pets_allowed: bool
    unfurnished: bool
    rent: Charge
    extras: list[Charge] = Field(max_length=12)
    coverage_quote: Detail
    size_quote: Detail
    pets_quote: str
    furnishing_quote: str

    def match(self, rule: Criteria, url: str, page: str) -> Match | None:
        if (
            self.city.casefold() != rule.city.casefold()
            or self.region.casefold() != rule.region.casefold()
            or self.currency != rule.currency
            or self.size < rule.minimum_size
        ):
            return None
        size = re.sub(r"(?<=\d)\s*(?:½|1/2)", ".5", self.size_quote)
        if quoted_number(size, size, self.size) is None:
            return None
        quotes = [self.coverage_quote, self.size_quote]
        if rule.pets_required:
            if not self.pets_allowed:
                return None
            quotes.append(self.pets_quote)
        if rule.unfurnished_required:
            if not self.unfurnished:
                return None
            quotes.append(self.furnishing_quote)
        normalized = " ".join(page.split())
        if any(not q.strip() or " ".join(q.split()) not in normalized for q in quotes):
            return None
        total = Decimal(0)
        for charge in [self.rent, *self.extras]:
            amount = charge.verified(page)
            if amount is None:
                return None
            total += amount
        if total > rule.monthly_limit:
            return None
        return Match(url=url, total=total, currency=self.currency)
