"""Reviewable rental requirements and deterministic matching of public listings."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field

from roomkit_assistant.cards.schema import Data, Detail, Label
from roomkit_assistant.numeric_evidence import quoted_number
from roomkit_assistant.skill_tasks.search import Preview, Search, SearchResult, mentions, supported

type SizeUnit = Literal["rooms", "bedrooms", "m²", "ft²"]


class Criteria(Search):
    skill = "rental-watch"
    prompt = """Extract the facts for one rental listing.
Return null for an index, multiple units, unavailable or ambiguous offers, or if
the location, monthly rent, currency, size, or required costs cannot be verified.
Use the specified city and region spelling only when the listing is in that exact area.
Copy the address or location into location_quote, including the city and requested region.
Report size_unit as rooms, bedrooms, m² or ft² as stated. Include the unit in size_quote.
For a standalone fractional room count copy the whole number and fraction.
Never infer bedrooms from rooms or convert area units.
Use decimal numbers for fractional sizes. Use an empty region when none was requested.
Use false and an empty quote for a missing pet or furnishing policy. Restrictions
on species or conditional acceptance do not establish a general pet policy.
All mandatory costs and requested utilities must be explicitly included or have
a stated fixed monthly price. Unknown, variable or estimated costs mean null.
Return the monthly rent and each additional mandatory monthly charge exactly once.
Use short verbatim quotes from the page for each amount and property, including
coverage_quote for the terms covering costs. Do not compute totals.
Return only JSON in this shape, or null:
{"city":"...","region":"...","location_quote":"...","currency":"...","size":5.5,"size_unit":"rooms","pets_allowed":true,
"unfurnished":true,"rent":{"amount":1000,"quote":"..."},
"extras":[{"amount":25,"quote":"..."}],"coverage_quote":"...","size_quote":"...",
"pets_quote":"...","furnishing_quote":"..."}"""

    city: Label
    region: Label | None = None
    currency: str = Field(pattern="^[A-Z]{3}$")
    monthly_limit: int = Field(gt=0, le=100_000_000)
    minimum_size: float = Field(gt=0, description="Minimum in the requested unit.")
    size_unit: SizeUnit = "rooms"
    pets_required: bool
    unfurnished_required: bool
    included_costs: list[Label] = Field(
        max_length=8, description="Utilities to include in the ceiling."
    )

    def page_request(self) -> str:
        return self.model_dump_json(exclude={"query", "sites", "monthly_limit", "minimum_size"})

    def read(self, raw: str, url: str, page: str) -> Match | None:
        return Listing.model_validate_json(raw).match(self, url, page)

    @property
    def preview(self) -> Preview:
        place = ", ".join(filter(None, (self.city, self.region)))
        return Preview(
            self.city,
            self.budget,
            " · ".join([*self.policies, "Fees included"]),
            f"{place} · {self.budget}",
            self.details,
        )

    @property
    def budget(self) -> str:
        size = f"{self.minimum_size:g}"
        if size.endswith(".5"):
            size = size[:-2] + "½"
        return f"{size}+ {self.size_unit} · ≤ {self.monthly_limit} {self.currency}/month"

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


class Match(SearchResult):
    total: Decimal = Field(gt=0, decimal_places=2)
    currency: str = Field(pattern="^[A-Z]{3}$")

    @property
    def label(self) -> str:
        return f"{self.total.normalize():f} {self.currency}/month · {urlsplit(self.url).hostname}"


class Charge(Data):
    amount: float = Field(gt=0, le=100_000_000)
    quote: Detail

    def verified(self, page: str, currency: str) -> Decimal | None:
        value = quoted_number(page, self.quote, self.amount, currency)
        if value is None:
            return None
        number = Decimal(str(value))
        return number if number == number.quantize(Decimal("0.01")) else None


class Listing(Data):
    """Single listing extracted from one fetched page. URLs never come from a model."""

    city: Label
    region: str = ""
    location_quote: str = Field(default="", max_length=300)
    currency: Label
    size: float
    size_unit: SizeUnit = "rooms"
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
            or (self.location_quote and not supported(page, self.location_quote))
            or not mentions(self.location_quote or page, rule.city)
            or (rule.region and not mentions(self.location_quote or page, rule.region))
            or (rule.region and self.region.casefold() != rule.region.casefold())
            or self.currency != rule.currency
            or self.size_unit != rule.size_unit
            or self.size < rule.minimum_size
        ):
            return None
        if not _verified_size(
            page,
            self.size_quote,
            self.size,
            rule.size_unit,
            (self.pets_quote, self.furnishing_quote, self.coverage_quote),
        ):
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
        if not supported(page, *quotes):
            return None
        total = Decimal(0)
        for charge in [self.rent, *self.extras]:
            amount = charge.verified(page, rule.currency)
            if amount is None:
                return None
            total += amount
        if total > rule.monthly_limit:
            return None
        return Match(url=url, total=total, currency=self.currency)


_SIZE_UNITS = {
    "rooms": r"rooms?",
    "bedrooms": r"bedrooms?|beds?|br",
    "m²": r"m[²2]|sq\.? *m|square met(?:er|re)s?",
    "ft²": r"ft[²2]|sq\.? *ft|square (?:feet|foot)",
}


def _verified_size(
    page: str, quote: str, size: float, unit: SizeUnit, policies: tuple[str, ...]
) -> bool:
    """Check the full size in context. A distance or a price is not a room count."""

    def normalize(text: str) -> str:
        return re.sub(r"(?<=\d)\s*(?:½|1/2)", ".5", " ".join(text.split()))

    text, excerpt = normalize(page), normalize(quote)
    if quoted_number(text, excerpt, size) is None:
        return False
    number = re.escape(f"{size:g}").replace(r"\.", "[.,]")
    pattern = rf"(?<![\d.,]){number}\s*(?:{_SIZE_UNITS[unit]})(?!\w)"
    if re.search(pattern, excerpt, flags=re.I):
        return True
    # Some markets list room counts as a standalone mixed fraction.
    if unit != "rooms" or size % 1 != 0.5 or not re.fullmatch(number, excerpt):
        return False
    tail = text[text.index(excerpt) + len(excerpt) :].lstrip()
    return (
        not tail
        or not tail[0].isalpha()
        or any(policy and tail.startswith(policy) for policy in policies)
    )
