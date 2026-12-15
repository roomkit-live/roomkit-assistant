"""Console activity and diagnostic logs for the desktop application."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from roomkit_assistant.paths import DIR_NAME, MAC_DIR_NAME

# Only explicit milestones belong on the console alongside warnings and errors.
activity = logging.getLogger("roomkit_assistant.activity")


def debug_enabled() -> bool:
    """Detailed logs and raw MCP server output can contain private data."""
    return os.environ.get("DEBUG", "").lower() in {"1", "true", "yes", "on"}


class _ConsoleFormatter(logging.Formatter):
    """Keep tracebacks and multiline diagnostics in the file."""

    def format(self, record: logging.LogRecord) -> str:
        time = self.formatTime(record, "%H:%M:%S")
        source = "" if record.name == activity.name else f"[{record.name.rsplit('.', 1)[-1]}] "
        message = record.getMessage()
        first = message.splitlines()[0] if message else ""
        if len(first) > 200:
            first = first[:200] + "…"
        if record.exc_info and record.exc_info[0]:
            first += f" ({record.exc_info[0].__name__}, see {DIR_NAME}.log)"
        elif first != message:
            first += f" (see {DIR_NAME}.log)"
        return f"{time} {record.levelname:<7} {source}{first}"


def configure_logging() -> None:
    """Start a fresh UTF-8 file only on app launch. Importing for --doctor must preserve it."""
    if sys.platform == "darwin":
        directory = Path.home() / "Library" / "Logs" / MAC_DIR_NAME
    else:
        data = os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")
        directory = Path(data) / DIR_NAME / "logs"
    directory.mkdir(parents=True, exist_ok=True)

    debug = debug_enabled()
    console = logging.StreamHandler()
    log = logging.FileHandler(directory / f"{DIR_NAME}.log", mode="w", encoding="utf-8")
    if not debug:
        console.setFormatter(_ConsoleFormatter())
        console.addFilter(lambda r: r.levelno >= logging.WARNING or r.name == activity.name)
        # Keep application context, without SDK traffic, HTTP URLs or per-frame audio logs.
        log.addFilter(
            lambda r: r.levelno >= logging.WARNING or r.name.startswith("roomkit_assistant.")
        )

    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        handlers=[console, log],
        force=True,
    )
    logging.getLogger("opentelemetry").setLevel(logging.WARNING)
