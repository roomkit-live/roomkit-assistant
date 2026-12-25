"""Run one command in a terminal window of the user's, and learn how it ended.

macOS and Linux terminals open a program and return at once, without its exit
status: a short script runs the command and writes the status to a file.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess  # nosec B404 — argv lists only, never shell=True
import sys
import tempfile
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path

from roomkit_assistant.cli_exec import child_env, search_path

# What precedes the program to run, the desktop's own choice first.
_LINUX_TERMINALS = (
    ("xdg-terminal-exec",),
    ("x-terminal-emulator", "-e"),
    ("gnome-terminal", "--"),
    ("konsole", "-e"),
    ("xfce4-terminal", "-x"),
    ("xterm", "-e"),
)

_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

_SCRIPT = """\
#!/bin/sh
trap '{{ echo "$?" > {status}; }} 2>/dev/null' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
cd {cwd} || exit 1
{environment}
{command}
exit $?
"""


def _opener() -> list[str] | None:
    """What opens a script in a terminal here."""
    if sys.platform == "darwin":
        return ["/usr/bin/open"]
    for program, *args in _LINUX_TERMINALS:
        if binary := shutil.which(program, path=search_path()):
            return [binary, *args]
    return None


def can_run(program: str) -> bool:
    """Whether a terminal can open here and give *program* its arguments unchanged."""
    if sys.platform == "win32":
        # cmd.exe parses the arguments of a batch file a second time.
        return Path(program).suffix.lower() not in (".cmd", ".bat")
    return _opener() is not None


class TerminalRun:
    """A command in a terminal window. OSError when no terminal could open."""

    def __init__(
        self,
        argv: Sequence[str],
        *,
        cwd: str,
        env: Mapping[str, str],
        unset: Collection[str] = (),
    ) -> None:
        self._folder: Path | None = None
        if sys.platform == "win32":
            variables = {k: v for k, v in child_env().items() if k not in unset}
            self._process = subprocess.Popen(  # nosec B603 — argv list, never shell=True
                list(argv),
                cwd=cwd,
                env={**variables, **env},
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )
            return
        opener = _opener()
        if opener is None:
            raise FileNotFoundError("No terminal application found.")
        self._folder = Path(tempfile.mkdtemp(prefix="roomkit-terminal-"))
        script = self._folder / "run.command"
        script.write_text(self._script(argv, cwd, env, unset), encoding="utf-8")
        script.chmod(0o700)
        try:
            self._process = subprocess.Popen(  # nosec B603 — argv list, never shell=True
                [*opener, str(script)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=child_env(),
                start_new_session=True,
            )
        except OSError:
            self.discard()
            raise

    def _script(
        self, argv: Sequence[str], cwd: str, env: Mapping[str, str], unset: Collection[str]
    ) -> str:
        if invalid := [name for name in (*env, *unset) if not _VARIABLE.fullmatch(name)]:
            raise ValueError(f"Not an environment variable name: {invalid[0]!r}")
        lines = [f"unset {name}" for name in unset]
        lines += [f"export {name}={shlex.quote(value)}" for name, value in env.items()]
        return _SCRIPT.format(
            status=shlex.quote(str(self._status)).replace("'", "'\\''"),
            cwd=shlex.quote(cwd),
            environment="\n".join(lines),
            command=shlex.join(argv),
        )

    @property
    def _status(self) -> Path:
        assert self._folder is not None
        return self._folder / "status"

    def exit_code(self) -> int | None:
        """The command's exit status, None until it is known."""
        opened = self._process.poll()
        if self._folder is None:
            return opened
        try:
            return int(self._status.read_text())
        except (OSError, ValueError):
            # Terminals return 0 once their window is open.
            return opened or None

    def discard(self) -> None:
        """Forget the command. Its window stays: closing it is up to the user."""
        if self._folder is not None:
            shutil.rmtree(self._folder, ignore_errors=True)
