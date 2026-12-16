"""Shared contract for approved public searches and their saved results."""

from __future__ import annotations

import re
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


def hostname(value: str) -> str:
    """A site is a public DNS name, never a URL, search operator or port."""
    site = value.strip().rstrip(".").encode("idna").decode("ascii").lower()
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if (
        len(site) > 253
        or not re.fullmatch(rf"(?:{label}\.)+[a-z][a-z0-9-]+", site)
        or site.endswith((".local", ".internal", ".localhost"))
    ):
        raise ValueError("Expected a public hostname")
    return site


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
    needs_sites: ClassVar[bool] = False
    query: Detail = Field(
        description="Short query in the posting language. No site operators or personal details."
    )
    sites: list[str] = Field(
        default_factory=list,
        max_length=3,
        description=(
            "Required for jobs. Choose hosts with direct listings, such as "
            "job-boards.greenhouse.io or jobs.lever.co. Respect the user's choices."
        ),
    )

    @field_validator("sites")
    @classmethod
    def validate_sites(cls, sites: list[str]) -> list[str]:
        return list(dict.fromkeys(hostname(site) for site in sites))

    def for_review(self) -> Search:
        """Prepare new proposals only. Stored searches retain their approved query."""
        return self

    @property
    def plan(self) -> str:
        if not self.sites:
            return self.query
        return f"{self.query}\nSites  ·  {', '.join(self.sites)}"

    @property
    @abstractmethod
    def preview(self) -> Preview: ...

    def page_request(self) -> str:
        return self.model_dump_json(exclude={"query", "sites"})

    @abstractmethod
    def read(self, raw: str, url: str, page: str) -> SearchResult | None: ...


def supported(page: str, *quotes: str) -> bool:
    text = " ".join(page.split())
    return all(q.strip() and " ".join(q.split()) in text for q in quotes)
