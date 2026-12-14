"""Format one local calendar day for the agenda card."""

from datetime import date

from roomkit_assistant.cards.agenda.model import Agenda
from roomkit_assistant.cards.schema import Row


def _event(item: dict, day: str) -> Row:
    start, end = item["start"], item["end"]
    value = "All day"
    details = []
    if len(start) > 10:
        value = "Ongoing" if start[:10] < day else start[11:]
        until = end[11:] if end[:10] == day else end.replace("T", " ")
        details.append(f"Until {until}")
    if item.get("location"):
        details.append(item["location"])
    return Row(label=item["title"], value=value, detail=" · ".join(details)[:240])


def agenda_card(result: dict, source: str) -> Agenda:
    day = result["date"]
    title = date.fromisoformat(day).strftime("%a %d %b %Y")
    if result["truncated"]:
        title += " · First 18"
    return Agenda(title=title, source=source, items=[_event(e, day) for e in result["events"]])
