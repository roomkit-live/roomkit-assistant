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
    needs_sites = True
    role: Label = Field(description="Role or field, in the user's words.")
    location: Label = Field(
        description="Place name only, in the listing language. Put work arrangements in work_mode."
    )
    work_mode: Mode = Field(
        default="any", description="Work arrangement. Keep it out of requirements."
    )
    requirements: list[Label] = Field(
        default_factory=list,
        max_length=8,
        description="Only skills the user requires. Do not add skills, location or work mode.",
    )

    prompt = """Check one active job posting against the requested role, location and requirements.
Return null for an index, a closed position, an uncertain match or any unmet condition.
Match the role and qualifications by meaning across languages. Accept equivalent job titles.
Check where the applicant can work. A remote role may still exclude the requested country.
Require the specified place in the work eligibility statement. Reject incompatible restrictions.
Use remote, hybrid, on_site or any (unspecified) for work_mode. Copy the title, employer,
location and evidence verbatim. Include one short quote per requirement in order.
Copy pay only when stated, preserving its currency and period. Never estimate or convert.
Return only a posting in this JSON shape. If there is no match return the single word null.
{"title":"...","employer":"...","location":"...","work_mode":"remote",
"mode_quote":"...","requirement_quotes":[],"pay":""}"""

    def for_review(self) -> Criteria:
        # A work mode copied into the place name breaks exact eligibility checks.
        place = self.location
        if self.work_mode != "any":
            place = re.sub(
                rf"\s*\({re.escape(self.work_mode)}\)$", "", place, flags=re.IGNORECASE
            ).strip()
        query = self.query if _mentions(self.query, place) else f"{self.query} {place}"
        return Criteria.model_validate(self.model_dump() | {"location": place, "query": query})

    @property
    def preview(self) -> Preview:
        mode = _MODES[self.work_mode]
        caption = " · ".join([mode, *self.requirements])
        return Preview(
            self.location, self.role, caption, f"{self.role} · {self.location}", caption
        )

    def read(self, raw: str, url: str, page: str) -> Match | None:
        posting = Posting.model_validate_json(raw)
        # Extra evidence for a title or work mode is not a new requirement.
        evidence = posting.requirement_quotes[: len(self.requirements)]
        quotes = [posting.title, posting.employer, posting.location, *evidence]
        if not _mentions(posting.location, self.location):
            return None
        if len(evidence) != len(self.requirements) or any(
            len(term.split()) == 1 and not _mentions(quote, term)
            for term, quote in zip(self.requirements, evidence, strict=True)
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
