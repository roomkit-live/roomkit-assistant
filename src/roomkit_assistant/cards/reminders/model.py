"""Read-only preview of reminders returned by a service."""

from roomkit_assistant.cards.schema import Rows


class Reminders(Rows):
    kind = "reminders"
    usage = "title, items (label = confirmed reminder, value = due time). Does not set alerts."
