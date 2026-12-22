"""Use a saved HTTP connection for an explicit, read-only smart home source."""

from __future__ import annotations

import json
import re
from typing import Any

from roomkit_assistant.mcp_config import parse_mcp_servers, validate_mcp_http_url
from roomkit_assistant.mcp_manager import MCPManager

PROVIDER = "home_provider"
SERVER = "home_mcp_server_id"
LIVE_CONTEXT = "hubitat_get_live_context"
_HUBITAT_NAME = re.compile(r"(?<![a-z0-9])hubitat(?![a-z0-9])", re.IGNORECASE)


def connections(settings: dict) -> dict[str, dict]:
    """List plausible Hubitat sources locally, without contacting unrelated servers.

    The saved name is a discovery hint. HubitatReader checks the actual method
    before it sends any filters to the selected connection.
    """
    found: dict[str, dict] = {}
    seen = set()
    for config in parse_mcp_servers(settings.get("mcp_servers")):
        key = config.get("id")
        if not isinstance(key, str) or not key:
            continue
        if key in seen:
            found.pop(key, None)
            continue
        seen.add(key)
        name = config.get("name")
        if not isinstance(name, str) or not _HUBITAT_NAME.search(name):
            continue
        if config.get("transport") not in ("streamable_http", "sse") or "bundle" in config:
            continue
        try:
            validate_mcp_http_url(config.get("url"))
        except ValueError:
            continue
        found[key] = config
    return found


def home_connection_hint(settings: dict, off: frozenset[str]) -> str:
    """Describe an incomplete opt-in without exposing saved server names or addresses."""
    if settings.get(PROVIDER) != "hubitat" or "get_home_status" in off:
        return ""
    if settings.get(SERVER) in connections(settings):
        return ""
    return (
        "The smart home provider has no valid read-only connection. If asked about home "
        "states and no other connected source can answer, explain how to select the saved "
        "Hubitat server in Settings → Tools & Skills → Built-in tools → Smart home → Connection. "
        "General MCP access can stay off. Do not guess the device state."
    )


class HubitatReader:
    """A dedicated session exposes only the live-context read to the home tool."""

    def __init__(self, config: dict) -> None:
        # The Smart home selector grants an independent read. Do not change
        # the main MCP catalogue or import this server's instructions or skills.
        self._config = dict(config, enabled=True, instructions=False, skills=False)

    async def live_context(self, arguments: dict[str, Any]) -> str:
        manager = MCPManager([self._config], standby=True)
        try:
            await manager.connect_all()
            return await read_context(manager, arguments)
        finally:
            await manager.close_all()


async def read_context(manager: MCPManager, arguments: dict[str, Any]) -> str:
    if not manager.get_tool_server(LIVE_CONTEXT):
        raise ValueError("Live context unavailable")
    response = await manager.handle_tool_call(LIVE_CONTEXT, arguments)
    text = json.loads(response)["result"]
    if not isinstance(text, str):
        raise ValueError("Invalid home response")
    return text


def home_backend(settings: dict) -> Any:
    if settings.get(PROVIDER) != "hubitat":
        return None
    config = connections(settings).get(settings.get(SERVER, ""))
    if config is None:
        return None
    from roomkit_tools.home import HubitatMcpBackend

    return HubitatMcpBackend(HubitatReader(config))
