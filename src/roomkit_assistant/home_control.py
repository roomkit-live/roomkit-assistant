"""One narrowly scoped control session on an explicitly authorized home connection."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from roomkit_tools.home_control import HomeChange

from roomkit_assistant import home_sources

logger = logging.getLogger(__name__)

CONTROL = "control_home_device"
GRANT = "home_control_grant"
_METHODS = frozenset(
    {
        "hubitat_turn_on",
        "hubitat_turn_off",
        "hubitat_light_set",
        "hubitat_room_turn_on",
        "hubitat_room_turn_off",
        "hubitat_room_light_set",
    }
)


def model_command(arguments: dict) -> dict:
    """Voice providers can populate every field even for a simple on/off command."""
    command = arguments.copy()
    action = command.get("action")
    # Color and white accept optional brightness. Only zero is a placeholder there.
    # On/off ignores brightness, while set_level always needs it, including zero.
    for key, owner, upper in (
        ("level", "set_level", 0 if action in ("set_color", "set_white") else 100),
        ("hue", "set_color", 360),
        ("saturation", "set_color", 100),
        ("kelvin", "set_white", 6500),
    ):
        value = command.get(key)
        if owner != action and (value == "" or (type(value) is int and 0 <= value <= upper)):
            command.pop(key)
    if command.get("category") == "":
        command.pop("category")
    # Leave scope, unknown fields and invalid values for the shared validator.
    return command


def grant(config: dict) -> str:
    """Bind permission to the selected entry and endpoint without copying its URL."""
    identity = [config[key] for key in ("id", "transport", "url")]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


class _Commander:
    def __init__(self, manager: home_sources.MCPManager, active: Callable[[], bool]) -> None:
        self.manager = manager
        self.active = active
        self.sent = False
        self.verifications = 0
        self.stage = "connect"

    async def live_context(self, arguments: dict[str, Any]) -> str:
        if not self.active():
            raise ValueError("Home session ended")
        if self.sent:
            self.verifications += 1
        self.stage = "verification" if self.sent else "lookup"
        text = await home_sources.read_context(self.manager, arguments)
        self.stage = "observation" if self.sent else "target"
        return text

    async def send(self, method: str, arguments: dict[str, Any]) -> None:
        if self.sent or method not in _METHODS or not self.manager.get_tool_server(method):
            raise ValueError("Home command unavailable")
        if not self.active():
            raise ValueError("Home session ended")
        self.stage = "dispatch"
        self.sent = True
        response = await self.manager.handle_tool_call(method, arguments)
        if "result" not in json.loads(response):
            raise ValueError("Home command rejected")


class _ControlSession:
    """Keep resolution, the command and verification on the same MCP connection."""

    def __init__(self, config: dict, active: Callable[[], bool]) -> None:
        self.config = dict(config, enabled=True, instructions=False, skills=False)
        self.active = active

    def name(self) -> str:
        return "hubitat"

    async def apply(
        self,
        action: str,
        device: str | None = None,
        room: str | None = None,
        category: str | None = None,
        level: int | None = None,
        all_lights: bool | None = None,
        hue: int | None = None,
        saturation: int | None = None,
        kelvin: int | None = None,
    ) -> HomeChange:
        from roomkit_tools.home_control import HubitatControlBackend

        if not self.active():
            raise ValueError("Home session ended")
        manager = home_sources.MCPManager([self.config], standby=True)
        client = _Commander(manager, self.active)
        try:
            await manager.connect_all()
            backend = HubitatControlBackend(client)
            result = await backend.apply(
                action,
                device=device,
                room=room,
                category=category,
                level=level,
                all_lights=all_lights,
                hue=hue,
                saturation=saturation,
                kelvin=kelvin,
            )
            logger.info(
                "Home control verification: reads=%d confirmed=%s",
                client.verifications,
                result.confirmed,
            )
            return result
        except Exception:
            # Device labels, values, arguments and transport errors are private.
            logger.info("Home control stopped during %s", client.stage)
            raise
        finally:
            await manager.close_all()


def controller(settings: dict, active: Callable[[], bool]) -> Any:
    if not settings.get(GRANT) or settings.get(home_sources.PROVIDER) != "hubitat":
        return None
    config = home_sources.connections(settings).get(settings.get(home_sources.SERVER, ""))
    if not config or settings[GRANT] != grant(config):
        return None
    try:
        from roomkit_tools import ControlHomeDevice, HomeControlTool
    except ImportError:
        return None
    return ControlHomeDevice(HomeControlTool(backend=_ControlSession(config, active)))
