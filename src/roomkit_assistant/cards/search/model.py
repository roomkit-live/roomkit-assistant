"""Search highlights with their publishers, without active links."""

from pydantic import Field

from roomkit_assistant.cards.schema import Row, Rows

MAX_RESULTS = 18


class Search(Rows):
    kind = "search"
    usage = "title, items (label = result, value = publisher, detail = summary)."
    items: list[Row] = Field(min_length=1, max_length=MAX_RESULTS)
