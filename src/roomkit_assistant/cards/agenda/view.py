"""A dated schedule, with time on the left of each event."""

from roomkit_assistant.cards.rows import RowPanel


class AgendaButton(RowPanel):
    header_icon = "calendar"
    tint = "#514d83"
    color = "#d7caff"
    private = True
    empty = "No events"
