"""Location and date constraints for public event announcements."""

from __future__ import annotations

from datetime import date

from pydantic import Field, model_validator

from roomkit_assistant.cards.schema import Data, Detail, Label
from roomkit_assistant.skill_tasks.dates import verified_date
from roomkit_assistant.skill_tasks.search import Preview, Search, SearchResult, mentions, supported


class Criteria(Search):
    skill = "event-watch"
    needs_sites = True
    interest: Label
    location: Label = Field(description="City or area in the source language.")
    start_date: date | None = Field(default=None, description="First local date, YYYY-MM-DD.")
    end_date: date | None = Field(default=None, description="Last local date, YYYY-MM-DD.")
    prompt = """Match one upcoming public event to the interest and location.
Reject indexes, cancellations, past events, other places and uncertain matches.
Use the event date, never a publication date. Copy its full date without time,
event title, venue and location verbatim. Return null or JSON only.
{"title":"...","venue":"...","location":"...","day":"YYYY-MM-DD","date_quote":"..."}"""

    @model_validator(mode="after")
    def ordered(self) -> Criteria:
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("End date must follow the start date")
        return self

    def for_review(self) -> Criteria:
        if mentions(self.query, self.location):
            return self
        return Criteria.model_validate(
            self.model_dump() | {"query": f"{self.query} {self.location}"}
        )

    @property
    def preview(self) -> Preview:
        span = f"{self.start_date or 'Today'} → {self.end_date or 'No end date'}"
        target = f"{self.interest} · {self.location}"
        return Preview(self.location, self.interest, span, target, span)

    def read(self, raw: str, url: str, page: str) -> Match | None:
        event = Event.model_validate_json(raw)
        if (
            event.day < self._day
            or (self.start_date and event.day < self.start_date)
            or (self.end_date and event.day > self.end_date)
            or not mentions(event.location, self.location)
            or not verified_date(page, event.date_quote, event.day)
            or not supported(page, event.title, event.location, event.venue)
        ):
            return None
        return Match(
            url=url, title=event.title, location=event.location, venue=event.venue, day=event.day
        )


class Event(Data):
    title: Detail
    venue: Label
    location: Label
    day: date
    date_quote: Label


class Match(SearchResult):
    title: Detail
    venue: Label
    location: Label
    day: date

    @property
    def identities(self) -> tuple[str, ...]:
        return f"{self.day}/{self.url}", f"{self.day}/{self.venue}/{self.title}".casefold()

    @property
    def label(self) -> str:
        return f"{self.day} · {self.title} · {self.venue} · {self.location}"
