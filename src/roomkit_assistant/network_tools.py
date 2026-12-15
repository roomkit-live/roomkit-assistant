"""On-demand tools for a personal conversation, independent of device events."""

from __future__ import annotations

from typing import Any

from roomkit_tools import LocalNetwork, NetworkCheckTool, NetworkDevicesTool
from roomkit_tools.roomkit import NetworkCheck, NetworkDevices

from roomkit_assistant import tool_catalog
from roomkit_assistant.settings import load_setting
from roomkit_assistant.tool_catalog import NETWORK_TOOL_NAMES as NETWORK_TOOL_NAMES

SETTING = "network_tools_enabled"


def adapters(off: frozenset[str]) -> dict[str, Any]:
    """Building adapters does not start discovery. Only a tool call does."""
    wanted = set(NETWORK_TOOL_NAMES) - off
    if not wanted:
        return {}
    network = LocalNetwork(probe_devices=False)
    tools: dict[str, Any] = {}
    if "network_devices" in wanted:
        tools["network_devices"] = NetworkDevices(NetworkDevicesTool(network))
    if "network_check" in wanted:
        tools["network_check"] = NetworkCheck(NetworkCheckTool(network))
    return tools


def still_enabled(name: str) -> bool:
    """Settings can be revoked during a conversation or a discovery request."""
    if load_setting(SETTING) is not True:
        return False
    key = tool_catalog.SETTING
    return name not in tool_catalog.disabled_tools({key: load_setting(key)})
