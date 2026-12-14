"""Format incomplete reminders without assigning a time to date-only items."""

from datetime import date

from roomkit_assistant.cards.reminders.model import Reminders
from roomkit_assistant.cards.schema import Row


def _reminder(item: dict, filtered: bool) -> Row:
    due = item.get("due")
    if not due:
        return Row(label=item["title"], value="No date")
    if filtered:
        return Row(label=item["title"], value=due[11:] or "All day")
    day = date.fromisoformat(due[:10])
    return Row(label=item["title"], value=day.strftime("%d %b"), detail=due.replace("T", " "))


def reminders_card(result: dict, source: str) -> Reminders:
    day = result.get("date")
    title = date.fromisoformat(day).strftime("%a %d %b %Y") if day else "Open reminders"
    if result["truncated"]:
        title += " · First 18"
    return Reminders(
        title=title, source=source, items=[_reminder(r, bool(day)) for r in result["reminders"]]
    )
