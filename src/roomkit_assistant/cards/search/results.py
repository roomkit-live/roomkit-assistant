"""Collect displayable web sources for a single user request."""

from urllib.parse import urlsplit

from roomkit_assistant.cards.schema import Row
from roomkit_assistant.cards.search.model import MAX_RESULTS, Search


class WebSources(Search):
    """Only the host can append sources to a search card."""

    continuation: bool


def _clip(value: object, limit: int) -> str:
    text = " ".join(value.split()) if isinstance(value, str) else ""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _source(hit: object) -> tuple[str, Row] | None:
    if not isinstance(hit, dict) or not isinstance(url := hit.get("url"), str):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if parts.scheme not in ("http", "https") or not host or parts.username is not None:
            return None
        if any(c.isspace() for c in host):
            return None
        publisher = _clip(host.removeprefix("www."), 96)
        title = _clip(hit.get("title"), 96)
        row = Row(
            label=title or publisher,
            value=publisher if title else "",
            detail=_clip(hit.get("content"), 240),
        )
    except ValueError:
        return None
    return parts._replace(netloc=parts.netloc.lower(), fragment="").geturl(), row


class SearchResults:
    def __init__(self) -> None:
        self._rows: dict[str, Row] = {}

    def add(self, data: object) -> WebSources | None:
        """Accept ranked hits or the sources of a provider-generated answer."""
        payload = data.get("payload") if isinstance(data, dict) else None
        if not isinstance(payload, dict):
            return None
        match payload.get("kind"):
            case "results":
                hits = payload.get("results")
            case "answer":
                hits = payload.get("sources")
            case _:
                return None
        if not isinstance(hits, list):
            return None

        before = len(self._rows)
        for hit in hits:
            if len(self._rows) >= MAX_RESULTS:
                break
            if source := _source(hit):
                key, row = source
                self._rows.setdefault(key, row)
        if len(self._rows) == before:
            return None
        return WebSources(
            title="Web sources", items=list(self._rows.values()), continuation=before > 0
        )
