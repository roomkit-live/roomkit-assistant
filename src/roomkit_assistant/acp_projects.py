"""Coding agents the user has given a named project folder."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import NAMESPACE_URL, uuid5

from roomkit_assistant.acp_adapters import ADAPTER_PACKAGES, AGENTS, agent_command
from roomkit_assistant.acp_model import (
    CODE_MODES,
    SessionSettings,
    code_state_env,
    configure_session,
)
from roomkit_assistant.acp_sign_in import (
    browser_env,
    is_sign_in_error,
    sign_in_methods,
    sign_in_required,
    signed_out,
)
from roomkit_assistant.cli_exec import search_path
from roomkit_assistant.terminal_launch import can_run
from roomkit_assistant.updates import current_version

if TYPE_CHECKING:
    from acp.schema import InitializeResponse

_PROBE_TIME = 20
# The user signs in with a browser meanwhile.
_SIGN_IN_TIME = 600


def action_summary(tool: str, arguments: dict) -> str:
    """Describe the requested operation without interpreting a shell command's effects."""
    name = tool.removeprefix("Allow ").removesuffix("?").strip()
    key = name.casefold()
    if key in ("shell", "bash") or (key.startswith("run ") and "command" in arguments):
        return "run a terminal command"
    if key == "process_start" or (key.startswith("start ") and "command" in arguments):
        return "start a program"
    if key in ("read", "edit", "write", "delete"):
        path = arguments.get("path") or arguments.get("file_path")
        if isinstance(path, str) and 0 < len(Path(path).name) <= 64:
            return f"{key} {Path(path).name}"
        return f"{key} a file"
    if key == "patch":
        return "apply a patch"
    if name and len(name) <= 64 and "\n" not in name:
        if key.partition(" ")[0] in {"read", "edit", "write", "search", "list", "find"}:
            return name[:1].lower() + name[1:]
        return f"use “{name}”"
    return "perform this action"


@dataclass(frozen=True)
class ACPProject:
    agent: str
    name: str
    folder: str
    model: str = ""
    effort: str = ""
    mode: str = ""
    collaboration_mode: str = ""

    @property
    def label(self) -> str:
        return f"{AGENTS[self.agent][0]} · {self.name}"

    @property
    def channel_id(self) -> str:
        # Changing a folder never retargets a task that is already running.
        identity = [self.agent, self.name, self.folder]
        if self.model or self.effort or self.mode or self.collaboration_mode:
            identity.extend((self.model, self.effort))
        if self.mode or self.collaboration_mode:
            identity.append(self.mode)
        if self.collaboration_mode:
            identity.append(self.collaboration_mode)
        return "acp-" + uuid5(NAMESPACE_URL, json.dumps(identity)).hex

    def command(self) -> list[str]:
        if not Path(self.folder).is_absolute() or not Path(self.folder).is_dir():
            raise ValueError(f"Project folder unavailable: {self.folder}")
        argv = agent_command(self.agent)
        if not argv:
            if self.agent in ADAPTER_PACKAGES:
                raise ValueError(
                    f"Install the {AGENTS[self.agent][0]} adapter in "
                    "Settings → Integrations → ACP agents."
                )
            raise ValueError(f"Install roomkit-code to use {self.label}.")
        if self.agent == "roomkit-code" and self.mode:
            if self.mode not in CODE_MODES:
                raise ValueError(f"Unknown RoomKit Code mode “{self.mode}”.")
            return [*argv, "--mode", self.mode]
        return argv


def acp_projects(settings: dict | None) -> list[ACPProject]:
    raw = (settings or {}).get("acp_projects", "[]")
    try:
        rows = json.loads(raw)
    except (TypeError, ValueError):
        return []
    projects = []
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict):
            continue
        agent, name, folder = (row.get(k) for k in ("agent", "name", "folder"))
        if (
            isinstance(agent, str)
            and agent in AGENTS
            and isinstance(name, str)
            and name.strip()
            and isinstance(folder, str)
            and folder.strip()
        ):
            preferences = {
                key: value
                for key in ("model", "effort", "mode", "collaboration_mode")
                if isinstance(value := row.get(key), str)
            }
            projects.append(ACPProject(agent, name.strip(), folder, **preferences))
    return list(dict.fromkeys(projects))


def accept_status_notifications(connection: Any) -> None:
    # The 0.12 SDK predates these optional one-way updates. Accept them on this
    # connection only, leaving native handlers and all request routes intact.
    from acp.meta import CLIENT_METHODS
    from acp.router import Route

    for method in ("auth/status_update", "quota/status_update"):
        if method not in CLIENT_METHODS.values():
            connection._conn._handler.add_route(Route(method, None, "notification", optional=True))


async def test_connection(project: ACPProject, sign_in: str = "") -> SessionSettings:
    """Negotiate ACP and open a session in the project. Send no prompt.

    *sign_in* names the method to sign in with first. Raises SignInRequiredError,
    with the methods to choose from, when the agent asks for it.
    """
    from acp import PROTOCOL_VERSION, RequestError, spawn_agent_process
    from acp.schema import DeniedOutcome, RequestPermissionResponse

    from roomkit_assistant.cleanup import app_sockets

    class Probe:
        async def session_update(self, **kwargs: object) -> None:
            pass

        async def request_permission(self, **kwargs: object) -> RequestPermissionResponse:
            return RequestPermissionResponse(outcome=DeniedOutcome(outcome="cancelled"))

        def on_connect(self, connection: object) -> None:
            pass

    command, *args = project.command()
    async with (
        app_sockets(),
        asyncio.timeout(_PROBE_TIME) as limit,
        spawn_agent_process(
            Probe(),  # type: ignore[arg-type]  # Files and terminals stay the agent's own.
            command,
            *args,
            cwd=project.folder,
            env={
                "PATH": search_path(),
                **(code_state_env() if project.agent == "roomkit-code" else {}),
                **(browser_env() if sign_in else {}),
            },
        ) as (connection, _process),
    ):
        accept_status_notifications(connection)
        hello, capabilities = await _initialize(connection, terminal=can_run(command))
        if hello.protocol_version != PROTOCOL_VERSION:
            raise ValueError(f"Unsupported ACP version {hello.protocol_version}")
        methods = sign_in_methods(hello.auth_methods)
        try:
            if sign_in:
                now = asyncio.get_running_loop().time
                limit.reschedule(now() + _SIGN_IN_TIME)
                await connection.authenticate(method_id=sign_in)
                limit.reschedule(now() + _PROBE_TIME)
            elif await signed_out(connection, capabilities):
                raise sign_in_required(project, None, methods)
            opened = await connection.new_session(cwd=project.folder, mcp_servers=[])
        except RequestError as exc:
            if is_sign_in_error(exc):
                raise sign_in_required(project, exc, methods) from exc
            raise
        settings = await configure_session(project, connection, opened, preview=True)
        version = hello.agent_info.version if hello.agent_info else ""
        return replace(settings, agent_version=version)


async def _initialize(connection: Any, *, terminal: bool) -> tuple[InitializeResponse, dict]:
    """The agent's answer, and its capabilities as sent: the 0.12 SDK drops some."""
    from acp import PROTOCOL_VERSION
    from acp.schema import (
        AuthCapabilities,
        ClientCapabilities,
        Implementation,
        InitializeRequest,
        InitializeResponse,
    )
    from acp.utils import serialize_params

    request = InitializeRequest(
        protocol_version=PROTOCOL_VERSION,
        client_capabilities=ClientCapabilities(auth=AuthCapabilities(terminal=terminal)),
        client_info=Implementation(
            name="roomkit-assistant", title="roomkit assistant", version=current_version()
        ),
    )
    answer = await connection._conn.send_request("initialize", serialize_params(request))
    capabilities = answer.get("agentCapabilities") if isinstance(answer, dict) else None
    return InitializeResponse.model_validate(answer), capabilities or {}
