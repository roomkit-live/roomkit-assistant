"""The host selects the quote service. A saved listing never changes providers."""

from __future__ import annotations

from typing import Any

PROVIDER = "twelve-data"
BACKEND = f"stock:{PROVIDER}"
LABEL = "Twelve Data"
KEY = "twelve_data_api_key"


def available() -> bool:
    try:
        from roomkit_tools import watches
    except ImportError:
        return False
    return hasattr(watches, "TwelveDataWatch")


def blocked(settings: dict) -> str:
    if settings.get("stock_provider", PROVIDER) != PROVIDER:
        return "Stock provider disconnected"
    if not available():
        return "Stock quotes unavailable"
    if not str(settings.get(KEY) or "").strip():
        return "Twelve Data key required"
    return ""


def source(settings: dict) -> Any:
    from roomkit_tools import watches

    if reason := blocked(settings):
        raise PermissionError(reason)
    return watches.TwelveDataWatch(api_key=settings[KEY].strip())
