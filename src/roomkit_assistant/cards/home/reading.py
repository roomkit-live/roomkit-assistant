"""Only verified home tool results can replace the card with an empty reading."""

from roomkit_assistant.cards.schema import Row, Rows


class HomeReading(Rows):
    kind = "home"
    usage = "Read-only smart home snapshot."


def home_card(data: dict, filters: dict) -> HomeReading:
    rows = []
    for item in data["devices"]:
        room = item.get("room")
        details = [room, item.get("detail")]
        rows.append(
            Row(
                label=item["label"],
                value=item["state"],
                detail=" · ".join(filter(None, details))[:240],
            )
        )
    title = filters.get("room") or filters.get("device") or "Home"
    if data["truncated"]:
        title = f"{title[:84]} · Partial"
    source = "Hubitat" if data["provider"] == "hubitat" else data["provider"]
    return HomeReading(title=title, source=source, items=rows)
