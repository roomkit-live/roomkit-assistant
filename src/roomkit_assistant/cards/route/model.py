"""A route summary, independent of the directions provider."""

from roomkit_assistant.cards.schema import Label, OptionalDetail, Snapshot


class Route(Snapshot):
    kind = "route"
    usage = "origin, destination, value (travel time), optional detail (mode and distance)."
    origin: Label
    destination: Label
    value: Label
    detail: OptionalDetail = ""
