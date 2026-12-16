"""Recent reporting with a dated headline and verbatim supporting excerpt."""

from __future__ import annotations

from datetime import date
from urllib.parse import urlsplit

from pydantic import Field

from roomkit_assistant.cards.schema import Data, Detail, Label
from roomkit_assistant.skill_tasks.dates import verified_date
from roomkit_assistant.skill_tasks.search import Preview, Search, SearchResult, supported


class Criteria(Search):
    skill = "news-watch"
    needs_sites = True
    max_age_days: int = Field(
        default=2, ge=0, le=30, description="Oldest publication age in days."
    )
    prompt = """Find one relevant, dated report or official announcement about the query.
Reject indexes, ads, opinion, stale articles and uncertain matches. Use the original
publication date. Copy its exact date without the time, headline and one short sentence
that explains the development. Return null or JSON only.
{"headline":"...","published":"YYYY-MM-DD","date_quote":"...","excerpt":"..."}"""

    @property
    def preview(self) -> Preview:
        age = f"Maximum age · {self.max_age_days} days"
        return Preview("News", self.query, age, self.query, age)

    def page_request(self) -> str:
        return self.model_dump_json(exclude={"sites"})

    def read(self, raw: str, url: str, page: str) -> Match | None:
        article = Article.model_validate_json(raw)
        if not 0 <= (self._day - article.published).days <= self.max_age_days:
            return None
        if not verified_date(page, article.date_quote, article.published):
            return None
        if not supported(page, article.headline, article.excerpt):
            return None
        return Match(
            url=url,
            headline=article.headline,
            published=article.published,
            excerpt=article.excerpt,
        )


class Article(Data):
    headline: Detail
    published: date
    date_quote: Label
    excerpt: Detail


class Match(SearchResult):
    headline: Detail
    published: date
    excerpt: Detail

    @property
    def identities(self) -> tuple[str, ...]:
        headline = "".join(c for c in self.headline.casefold() if c.isalnum())
        return self.url, f"{self.published}/{headline}"

    @property
    def label(self) -> str:
        return (
            f"{self.headline} · {self.published} · {urlsplit(self.url).hostname}\n{self.excerpt}"
        )
