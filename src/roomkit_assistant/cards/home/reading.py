"""Only trusted device readings can supply targets for touch controls."""

from __future__ import annotations

from dataclasses import dataclass

from roomkit_assistant.cards.schema import Data, Row, Rows


class HomeTarget(Data):
    label: str
    room: str | None
    category: str
    dimmable: bool = False
    color: bool = False
    tunable_white: bool = False
    level: int | None = None
    hue: int | None = None
    saturation: int | None = None
    kelvin: int | None = None
    mode: str | None = None

    @property
    def adjustable(self) -> bool:
        return self.dimmable or self.color or self.tunable_white

    def allows(self, action: str) -> bool:
        return {
            "on": True,
            "off": True,
            "set_level": self.dimmable,
            "set_color": self.color,
            "set_white": self.tunable_white,
        }.get(action, False)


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
    value: int | None = None

    def arguments(self) -> dict:
        target = self.reading.targets[self.index]
        if target is None or not target.allows(self.action):
            raise ValueError("Invalid home action")
        args: dict = dict(
            action=self.action, device=target.label, category=target.category, room=target.room
        )
        field = {"set_level": "level", "set_color": "hue", "set_white": "kelvin"}.get(self.action)
        if field:
            args[field] = self.value
        return args


def _target(item: dict, category: str | None) -> HomeTarget | None:
    if item["state"] not in {"on", "off", "on (stale)", "off (stale)"}:
        return None
    lighting = item.get("lighting") or {}
    category = category or ("light" if lighting else "switch")
    if category not in ("light", "switch"):
        return None
    if category == "switch":
        lighting = {}
    return HomeTarget(label=item["label"], room=item.get("room"), category=category, **lighting)


def home_card(data: dict, filters: dict, *, controls: bool = False) -> HomeReading:
    rows = []
    targets = []
    for item in data["devices"]:
        room = item.get("room")
        details = [room, item.get("detail")]
        light = item.get("lighting") or {}
        if light.get("mode") == "white" and light.get("kelvin"):
            details.append(f"{light['kelvin']} K")
        elif light.get("mode") == "color" and light.get("hue") is not None:
            details.append(f"Hue {light['hue']}°")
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
