"""Locate coding agents and plan user-local installs of their ACP adapters."""

from __future__ import annotations

import json
import shlex
import shutil
import sys
from pathlib import Path

from roomkit_assistant.cli_exec import resolve_command
from roomkit_assistant.components import Installer, InstallPlan
from roomkit_assistant.paths import data_dir
from roomkit_assistant.updates import is_newer

AGENTS = {
    "roomkit-code": ("roomkit-code", "roomkit-code --acp"),
    "claude-code": ("Claude Code", "claude-agent-acp"),
    "codex": ("Codex", "codex-acp"),
}

ADAPTER_PACKAGES = {
    "claude-code": "@agentclientprotocol/claude-agent-acp@0.117.0",
    "codex": "@agentclientprotocol/codex-acp@2.14.1",
}


def _prefix() -> Path:
    return data_dir() / "acp-adapters"


def managed_adapter(agent: str) -> str | None:
    bindir = _prefix() if sys.platform == "win32" else _prefix() / "bin"
    return shutil.which(AGENTS[agent][1], path=str(bindir))


def adapter_version(agent: str, binary: str) -> str:
    """Read the npm install without running a connector or contacting the registry."""
    if agent not in ADAPTER_PACKAGES:
        return ""
    package = ADAPTER_PACKAGES[agent].rsplit("@", 1)[0]
    try:
        # npm links to dist/index.js on Unix and creates a .cmd shim on Windows.
        path = Path(binary)
        root = (
            path.parent / "node_modules" / package
            if sys.platform == "win32"
            else path.resolve().parent.parent
        )
        manifest = json.loads((root / "package.json").read_bytes())
    except (OSError, RuntimeError, ValueError):
        return ""
    if isinstance(manifest, dict) and manifest.get("name") == package:
        version = manifest.get("version")
        if isinstance(version, str):
            return version
    return ""


def adapter_update(agent: str, current: str) -> str:
    """Offer only versions tested with this release of RoomKit."""
    target = ADAPTER_PACKAGES[agent].rsplit("@", 1)[1]
    return target if is_newer(target, current) else ""


def agent_command(agent: str) -> list[str] | None:
    existing = resolve_command(AGENTS[agent][1])
    if agent not in ADAPTER_PACKAGES or not (binary := managed_adapter(agent)):
        return existing
    # Preserve custom launchers and newer PATH installs. An older npm install
    # must not shadow the update the user installed in RoomKit.
    if existing and not is_newer(
        adapter_version(agent, binary), adapter_version(agent, existing[0])
    ):
        return existing
    return [binary]


def adapter_install_plan(agent: str) -> InstallPlan:
    package = ADAPTER_PACKAGES[agent]
    npm = resolve_command("npm")
    node = resolve_command("node")
    if npm and node and sys.platform == "win32":
        # QProcess starts executables directly. Use npm's JS entry point on Windows.
        cli = Path(npm[0]).parent / "node_modules" / "npm" / "bin" / "npm-cli.js"
        npm = [*node, str(cli)] if cli.is_file() else None
    if not npm or not node:
        return InstallPlan(
            Installer.NONE, note="Install Node.js with npm, then reopen this dialog."
        )
    argv = (*npm, "install", "--global", "--prefix", str(_prefix()), package)
    return InstallPlan(Installer.APP, argv=argv, command=shlex.join(argv))
