"""Only trusted device readings can supply targets for touch controls."""

from __future__ import annotations

from dataclasses import dataclass

from roomkit_assistant.cards.schema import Data, Row, Rows


class HomeTarget(Data):
    label: str
    room: str | None
    category: str
    dimmable: bool


class HomeReading(Rows):
    kind = "home"
    usage = "Smart home observation."
    targets: tuple[HomeTarget | None, ...] = ()
    confirmed: bool | None = None


@dataclass(frozen=True)
class HomeTap:
    reading: HomeReading
    index: int
    action: str
    level: int | None = None

    def arguments(self) -> dict:
        target = self.reading.targets[self.index]
        if target is None:
            raise ValueError("Missing home target")
        return dict(
            action=self.action,
            device=target.label,
            category=target.category,
            room=target.room,
            level=self.level,
        )


def _target(item: dict, category: str | None) -> HomeTarget | None:
    if item["state"] not in {"on", "off", "on (stale)", "off (stale)"}:
        return None
    has_level = "level " in (item.get("detail") or "")
    category = category or ("light" if has_level else "switch")
    if category not in ("light", "switch"):
        return None
    return HomeTarget(
        label=item["label"],
        room=item.get("room"),
        category=category,
        dimmable=category == "light" and (has_level or item["state"].endswith("(stale)")),
    )


def home_card(data: dict, filters: dict, *, controls: bool = False) -> HomeReading:
    rows = []
    targets = []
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
        if controls:
            targets.append(
                _target(
                    item, filters.get("category") or ("light" if "confirmed" in data else None)
                )
            )
    title = filters.get("room") or filters.get("device") or "Home"
    if data["truncated"]:
        title = f"{title[:84]} · Partial"
    source = "Hubitat" if data["provider"] == "hubitat" else data["provider"]
    return HomeReading(
        title=title,
        source=source,
        items=rows,
        targets=tuple(targets),
        confirmed=data.get("confirmed"),
    )
