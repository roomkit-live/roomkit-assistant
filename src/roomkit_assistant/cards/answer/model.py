"""A short answer worth keeping in view, with an optional explanation."""

from roomkit_assistant.cards.schema import Label, OptionalDetail, Snapshot


class Answer(Snapshot):
    kind = "answer"
    usage = "title, value, optional detail for a conversion, calculation or translation."
    title: Label
    value: Label
    detail: OptionalDetail = ""
