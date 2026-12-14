"""One instruction per page. No countdown is implied by a duration in a step."""

from pydantic import Field

from roomkit_assistant.cards.schema import Detail, Label, Snapshot


class Recipe(Snapshot):
    kind = "recipe"
    usage = "title, steps (short instructions with ingredient quantities)."
    title: Label
    steps: list[Detail] = Field(min_length=1, max_length=24)
