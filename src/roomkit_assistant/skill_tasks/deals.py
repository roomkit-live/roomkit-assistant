"""Public offers for an exact product, market and price limit."""

from __future__ import annotations

import re
from decimal import Decimal
from urllib.parse import urlsplit

from pydantic import Field

from roomkit_assistant.cards.schema import Data, Detail, Label
from roomkit_assistant.numeric_evidence import quoted_number
from roomkit_assistant.skill_tasks.search import Preview, Search, SearchResult, supported


class Criteria(Search):
    skill = "deal-watch"
    needs_sites = True
    product: Detail = Field(description="Exact item, condition and required variant.")
    market: Label = Field(description="Country or sales region. Never include an address.")
    currency: str = Field(pattern="^[A-Z]{3}$")
    max_price: float = Field(gt=0, le=100_000_000, description="Inclusive price ceiling.")
    prompt = """Check one available retail offer for the exact product and market.
Reject other variants or markets, out-of-stock offers, member or financing prices,
indexes and ambiguous currencies. Check the requested conditions. Copy the exact
product name, current price quote and availability text. Preserve the currency.
Return null or JSON only. Never convert or estimate.
{"product":"...","price":120,"price_quote":"...","currency":"EUR","availability":"...","in_stock":true}"""

    def page_request(self) -> str:
        return self.model_dump_json(exclude={"query", "sites", "max_price", "currency"})

    @property
    def preview(self) -> Preview:
        limit = f"≤ {self.max_price:g} {self.currency}"
        return Preview(self.market, self.product, limit, f"{self.product} · {limit}", self.market)

    def read(self, raw: str, url: str, page: str) -> Match | None:
        offer = Offer.model_validate_json(raw)
        if (
            not offer.in_stock
            or not set(re.findall(r"\d+", self.product)) <= set(re.findall(r"\d+", offer.product))
            or offer.price > self.max_price
            or offer.currency != self.currency
            or not supported(page, offer.product, offer.availability, offer.price_quote)
            or quoted_number(page, offer.price_quote, offer.price, self.currency) is None
        ):
            return None
        return Match(
            url=url,
            product=offer.product,
            price=Decimal(str(offer.price)),
            currency=offer.currency,
            availability=offer.availability,
        )


class Offer(Data):
    product: Detail
    price: float = Field(gt=0)
    currency: str
    price_quote: Detail
    in_stock: bool
    availability: Detail


class Match(SearchResult):
    product: Detail
    price: Decimal = Field(gt=0)
    currency: str = Field(pattern="^[A-Z]{3}$")
    availability: Detail

    @property
    def identities(self) -> tuple[str, ...]:
        return (f"{self.url}/{self.price.normalize()}/{self.currency}",)

    @property
    def label(self) -> str:
        return (
            f"{self.product} · {self.price.normalize():f} {self.currency} · "
            f"{urlsplit(self.url).hostname} · {self.availability}"
        )
