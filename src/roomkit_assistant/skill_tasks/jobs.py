"""Job-specific criteria and evidence from one public vacancy."""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

from pydantic import Field

from roomkit_assistant.cards.schema import Data, Detail, Label, OptionalLabel
from roomkit_assistant.skill_tasks.search import Preview, Search, SearchResult, supported

type Mode = Literal["remote", "hybrid", "on_site", "any"]
_MODES = {
    "remote": "Remote",
    "hybrid": "Hybrid",
    "on_site": "On site",
    "any": "Any work arrangement",
}


def _mentions(text: str, term: str) -> bool:
    """Compare a reviewed location or term with the exact evidence on the page."""

    def fold(value: str) -> str:
        normalized = unicodedata.normalize("NFKD", value.casefold())
        return " ".join("".join(c for c in normalized if not unicodedata.combining(c)).split())

    needle = fold(term)
    return bool(needle and re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", fold(text)))


class Criteria(Search):
    skill = "job-watch"
    role: Label = Field(description="Role or field, in the user's words.")
    location: Label = Field(
        description="Place name only, in the listing language. Put work arrangements in work_mode."
    )
    work_mode: Mode = "any"
    requirements: list[Label] = Field(
        default_factory=list,
        max_length=8,
        description="Terms that must appear in the posting, in its language.",
    )

    prompt = """Check one active job posting against the requested role, location and requirements.
Return null for an index, a closed position, an uncertain match or any unmet condition.
Match the role by meaning in the listing language. Check where the applicant can work.
Require the specified place in the work eligibility statement. Reject incompatible restrictions.
Use remote, hybrid, on_site or any (unspecified) for work_mode. Copy the title, employer,
location and evidence verbatim. Include one short quote per requirement in order.
Copy pay only when stated, preserving its currency and period. Never estimate or convert.
Return only a posting in this JSON shape. If there is no match return the single word null.
{"title":"...","employer":"...","location":"...","work_mode":"remote",
"mode_quote":"...","requirement_quotes":[],"pay":""}"""

    @property
    def preview(self) -> Preview:
        mode = _MODES[self.work_mode]
        caption = " · ".join([mode, *self.requirements])
        return Preview(
            self.location, self.role, caption, f"{self.role} · {self.location}", caption
        )

    def read(self, raw: str, url: str, page: str) -> Match | None:
        posting = Posting.model_validate_json(raw)
        quotes = [posting.title, posting.employer, posting.location, *posting.requirement_quotes]
        if not _mentions(posting.location, self.location):
            return None
        if len(posting.requirement_quotes) != len(self.requirements) or any(
            not _mentions(quote, term)
            for term, quote in zip(self.requirements, posting.requirement_quotes, strict=True)
        ):
            return None
        if self.work_mode != "any":
            if posting.work_mode != self.work_mode:
                return None
            quotes.append(posting.mode_quote)
        if not supported(page, *quotes):
            return None
        return Match(
            url=url,
            title=posting.title,
            employer=posting.employer,
            location=posting.location,
            work_mode=posting.work_mode,
            pay=posting.pay if supported(page, posting.pay) else "",
        )


class Posting(Data):
    title: Label
    employer: Label
    location: Label
    work_mode: Mode
    mode_quote: str = ""
    requirement_quotes: list[Detail] = Field(default_factory=list, max_length=8)
    pay: OptionalLabel = ""


class Match(SearchResult):
    title: Label
    employer: Label
    location: Label
    work_mode: Mode
    pay: OptionalLabel = ""

    @property
    def label(self) -> str:
        return " · ".join(filter(None, (self.title, self.employer, self.location, self.pay)))
