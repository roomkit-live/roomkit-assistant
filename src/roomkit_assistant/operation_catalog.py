"""A display-only cache of the last complete listing, never a source of authority."""

from __future__ import annotations

import json
import re
from typing import Any

from PySide6.QtCore import QSettings
from roomkit_tools import ToolError

_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _key(grant: str) -> str:
    return "operation_catalog/" + grant.encode().hex()


def save(grant: str, operations: dict[str, bool]) -> None:
    # No descriptions, schemas, server addresses, credentials or call arguments.
    names = {k: v is True for k, v in operations.items() if _NAME.fullmatch(k)}
    QSettings().setValue(_key(grant), json.dumps(names, sort_keys=True))


def read(grant: str) -> dict[str, bool] | None:
    raw = QSettings().value(_key(grant))
    try:
        data = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return {k: v is True for k, v in data.items() if _NAME.fullmatch(k)}


def for_integration(key: str, config: dict) -> dict[str, bool] | None:
    if key.startswith("mcp:"):
        return read(key)
    # Account definitions are local contracts. No OAuth, network or mail access.
    from roomkit_assistant.microsoft_account import MicrosoftError
    from roomkit_assistant.microsoft_graph import GraphHost

    try:
        from roomkit_tools import AppleMail, MicrosoftGraph

        if config["provider"] == "apple":
            return {tool["name"]: True for tool in AppleMail().definitions()}
        graph = MicrosoftGraph(config["service"], config["write"], GraphHost(config, None))
        return {t["name"]: not graph.changes_state(t["name"]) for t in graph.definitions()}
    except (ImportError, MicrosoftError, ToolError, RuntimeError, ValueError):
        return None


def read_only(tool: Any) -> bool:
    # A server hint is only used for a user-initiated conversation preset.
    hints = getattr(tool, "annotations", None)
    return (
        getattr(hints, "read_only_hint", None) is True
        and getattr(hints, "destructive_hint", None) is not True
    )


async def refresh(config: dict) -> bool:
    from roomkit_assistant.mcp_manager import MCPManager

    manager = MCPManager([config])
    try:
        await manager.connect_all()
        return not manager.failed_servers and bool(manager.listed)
    finally:
        await manager.close_all()
