"""Search the reviewed sites and distribute the page budget across them."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import Any, Literal
from urllib.parse import urlsplit

from roomkit_assistant.cards.schema import Data
from roomkit_assistant.skill_tasks.search import Brief, Search, SearchResult, canonical

PAGE_LIMIT = 5


class Source(Data):
    status: Literal[
        "matched",
        "available",
        "no match",
        "unavailable",
        "unverified",
        "outside scope",
        "search failed",
        "no results",
    ]
    site: str
    url: str = ""


@dataclass
class Scan:
    matches: list[SearchResult] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    briefing: Brief | None = None

    @property
    def failures(self) -> int:
        return sum(
            s.status in ("unavailable", "unverified", "outside scope", "search failed")
            for s in self.sources
        )

    @property
    def failed(self) -> bool:
        return bool(self.failures) and not any(
            s.status in ("matched", "no match", "available") for s in self.sources
        )


def within_site(url: str, site: str) -> bool:
    host = urlsplit(url).hostname or ""
    return not site or host == site or host.endswith("." + site)


def links(data: dict) -> list[str]:
    payload = data["payload"]
    key = {"results": "results", "answer": "sources"}[payload["kind"]]
    result: dict[str, None] = {}
    for hit in payload[key]:
        try:
            result[canonical(hit["url"])] = None
        except (KeyError, TypeError, ValueError):
            continue
    if not result and (payload[key] or key == "sources"):
        raise ValueError("No usable sources")
    return list(result)[:PAGE_LIMIT]


async def targets(search: Any, criteria: Search, scan: Scan) -> list[tuple[str, str]]:
    async def lookup(site: str) -> list[str]:
        query = f"site:{site} {criteria.query}" if site else criteria.query
        result = await search.search(query, limit=PAGE_LIMIT)
        return [url for url in links(result["data"]) if within_site(url, site)]

    sites = criteria.sites or [""]
    results = await asyncio.gather(*(lookup(site) for site in sites), return_exceptions=True)
    batches = []
    for site, hits in zip(sites, results, strict=True):
        if isinstance(hits, BaseException):
            if isinstance(hits, asyncio.CancelledError):
                raise hits
            scan.sources.append(Source(site=site, status="search failed"))
        elif not hits:
            scan.sources.append(Source(site=site, status="no results"))
        else:
            batches.append([(url, site) for url in hits])

    selected: dict[str, str] = {}
    for group in zip_longest(*batches):
        for pair in group:
            if pair:
                selected.setdefault(*pair)
                if len(selected) == PAGE_LIMIT:
                    return list(selected.items())
    return list(selected.items())
