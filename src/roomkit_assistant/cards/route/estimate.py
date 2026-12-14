"""Format the common route result independently of the selected service."""

from __future__ import annotations

import math

from roomkit_assistant.cards.route.model import Route

_MODES = {"driving": "Driving", "walking": "Walking", "cycling": "Cycling"}
_SERVICES = {"osrm": "OSRM", "graphhopper": "GraphHopper"}


class RouteEstimate(Route):
    """Only a direct tool result enables map attribution links."""


def route_card(data: dict) -> RouteEstimate:
    seconds = data["duration_seconds"]
    meters = data["distance_meters"]
    if not all(type(n) in (int, float) and math.isfinite(n) and n > 0 for n in (seconds, meters)):
        raise ValueError("Invalid route estimate")
    total = max(1, math.floor(seconds / 60 + 0.5))
    hours, minutes = divmod(total, 60)
    duration = " ".join(
        part
        for part in (f"{hours} h" if hours else "", f"{minutes} min" if minutes else "")
        if part
    )
    distance = f"{max(1, round(meters))} m" if meters < 1000 else f"{meters / 1000:.1f} km"
    return RouteEstimate(
        origin=data["origin"],
        destination=data["destination"],
        source=_SERVICES[data["provider"]],
        value=duration,
        detail=f"{_MODES[data['mode']]} · {distance}",
    )
