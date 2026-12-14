"""A schedule for the requested date, including a confirmed free day."""

from roomkit_assistant.cards.schema import Rows


class Agenda(Rows):
    kind = "agenda"
    usage = "title (date), items (value = time, label = event, detail = place)."
