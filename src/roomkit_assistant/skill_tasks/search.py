"""Shared contract for approved public searches and their saved results."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar
from urllib.parse import parse_qsl, urlencode, urlsplit

from pydantic import Field, field_validator

from roomkit_assistant.cards.schema import Data, Detail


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


class SearchResult(Data, ABC):
    url: str

    @field_validator("url")
    @classmethod
    def validate_link(cls, value: str) -> str:
        return canonical(value)

    @property
    @abstractmethod
    def label(self) -> str: ...


@dataclass(frozen=True)
class Preview:
    location: str
    headline: str
    caption: str
    target: str
    details: str


class Search(Data, ABC):
    """Each skill owns its criteria, review text and page interpretation."""

    skill: ClassVar[str]
    prompt: ClassVar[str]
    query: Detail = Field(
        description="Public search query in the local language. No personal details."
    )

    @property
    @abstractmethod
    def preview(self) -> Preview: ...

    def page_request(self) -> str:
        return self.model_dump_json(exclude={"query"})

    @abstractmethod
    def read(self, raw: str, url: str, page: str) -> SearchResult | None: ...


def supported(page: str, *quotes: str) -> bool:
    text = " ".join(page.split())
    return all(q.strip() and " ".join(q.split()) in text for q in quotes)
