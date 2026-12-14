"""One temporary, locally checkable list."""

from pydantic import Field

from roomkit_assistant.cards.schema import Row, Rows


class Checklist(Rows):
    kind = "checklist"
    usage = "title, items (label per shopping or packing item). Ticks only live on screen."
    items: list[Row] = Field(min_length=1, max_length=18)
