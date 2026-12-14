"""One temporary, locally checkable list."""

from pydantic import Field

from roomkit_assistant.cards.schema import Row, Rows


class Checklist(Rows):
    kind = "checklist"
    usage = "title, items (label per shopping or packing item). Ticks only live on screen."
    items: list[Row] = Field(min_length=1, max_length=18)


class ManagedChecklist(Checklist):
    """Read-only projection of a host-owned list. Never parsed from model input."""

    checked: frozenset[int]
    focus: int | None = None
