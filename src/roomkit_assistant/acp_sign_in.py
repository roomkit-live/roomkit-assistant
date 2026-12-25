"""Sign in to an ACP agent with the methods it announces.

An agent either runs its own flow when it is asked to ``authenticate``, or
names the arguments that open its sign-in in a terminal, added to the command
RoomKit already launches.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from roomkit_assistant import terminal_launch
from roomkit_assistant.acp_adapters import AGENTS
from roomkit_assistant.acp_model import code_state_env
from roomkit_assistant.cli_exec import search_path

if TYPE_CHECKING:
    from roomkit_assistant.acp_projects import ACPProject

AUTH_REQUIRED = -32000

# Where an agent keeps its account. The terminal reads the user's shell
# profile and the connection does not: both must look in the same place.
_ACCOUNT_LOCATION = {
    "roomkit-code": ("ROOMKIT_CODE_STATE_DIR", "XDG_DATA_HOME"),
    "claude-code": ("CLAUDE_CONFIG_DIR",),
    "codex": ("CODEX_HOME",),
}

# Variables that change which program runs, or whom it trusts. The protocol
# asks for the user's consent before an agent sets one.
_UNSAFE_ENV = re.compile(
    r"PATH|(LD|DYLD)_.*|NODE_.*|PYTHON.*|BASH_ENV|ENV|SHELL|ZDOTDIR"
    r"|(HTTPS?|ALL|NO)_PROXY|SSL_CERT_.*",
    re.IGNORECASE,
)

# What a sign-in needs to open a browser on Linux. The connection does without.
_BROWSER_ENV = (
    "BROWSER",
    "DBUS_SESSION_BUS_ADDRESS",
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "XAUTHORITY",
    "XDG_CURRENT_DESKTOP",
    "XDG_RUNTIME_DIR",
)


@dataclass(frozen=True)
class SignInMethod:
    id: str
    name: str
    description: str = ""
    # None for a method the agent runs itself.
    args: tuple[str, ...] | None = None
    env: dict[str, str] = field(default_factory=dict)


class SignInRequiredError(ValueError):
    """The agent opens no session before the user signs in."""

    def __init__(self, message: str, methods: tuple[SignInMethod, ...] = ()) -> None:
        super().__init__(message)
        self.methods = methods


def is_sign_in_error(error: BaseException) -> bool:
    return getattr(error, "code", None) == AUTH_REQUIRED


def sign_in_required(
    project: ACPProject, error: BaseException | None, methods: tuple[SignInMethod, ...]
) -> SignInRequiredError:
    agent = AGENTS[project.agent][0]
    message = f"{agent} needs you to sign in."
    # An agent that has more to say than the protocol's own words says it here.
    if error is not None and (reason := str(error)) != "Authentication required":
        message += f" {reason[:400]}"
    if not methods:
        message += f" Sign in to {agent} in a terminal, then test the connection again."
    return SignInRequiredError(message, methods)


def sign_in_methods(announced: Any) -> tuple[SignInMethod, ...]:
    """The methods this app can carry out, of those in an ``initialize`` response."""
    methods = []
    for method in announced or ():
        kind = getattr(method, "type", "agent")
        env = getattr(method, "env", None) or {}
        if kind == "terminal" and not any(map(_UNSAFE_ENV.fullmatch, env)):
            args = tuple(method.args or ())
        elif kind == "agent" and "api-key" not in (method.field_meta or {}):
            args = None
        else:
            # The others take a key from the app, which gives agents none.
            continue
        methods.append(SignInMethod(method.id, method.name, method.description or "", args, env))
    return tuple(methods)


def browser_env() -> dict[str, str]:
    if sys.platform != "linux":
        return {}
    return {name: os.environ[name] for name in _BROWSER_ENV if os.environ.get(name)}


def open_terminal(project: ACPProject, method: SignInMethod) -> terminal_launch.TerminalRun:
    """Start the project's agent as its connection does, with the method's arguments added."""
    state = code_state_env() if project.agent == "roomkit-code" else {}
    return terminal_launch.TerminalRun(
        [*project.command(), *(method.args or ())],
        cwd=project.folder,
        env={"PATH": search_path(), **state, **method.env},
        unset=[name for name in _ACCOUNT_LOCATION[project.agent] if name not in state],
    )


async def signed_out(connection: Any, capabilities: dict) -> bool:
    """Whether the agent says that its user must sign in.

    Some open a session anyway, and refuse its first message.
    """
    auth = capabilities.get("auth")
    if not isinstance(auth, dict) or auth.get("status") is None:
        return False
    from acp import RequestError

    try:
        # The 0.12 SDK predates this request.
        status = await connection._conn.send_request("auth/status", {})
    except RequestError:
        return False  # Unknown: opening the session tells.
    return isinstance(status, dict) and status.get("state") == "unauthenticated"
