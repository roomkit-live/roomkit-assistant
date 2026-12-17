"""Console activity and diagnostic logs for the desktop application."""

from __future__ import annotations

import logging
import os
import sys
from copy import copy
from pathlib import Path

from roomkit_assistant.paths import DIR_NAME, MAC_DIR_NAME

# Only explicit milestones belong on the console alongside warnings and errors.
activity = logging.getLogger("roomkit_assistant.activity")

# The SDK supplies the counters as logging arguments. Match only these two
# templates so other warnings (including dropped frames) pass through unchanged.
_UNDERRUN = "Speaker underrun #%d — buffer starved mid-response, re-priming"
_SLOW_CAPTURE = (
    "Capture subscriber %s took %.1fms on a %dms block (%d slow callbacks so "
    "far); a subscriber must enqueue the frame and return"
)


def debug_enabled() -> bool:
    """Detailed logs and raw MCP server output can contain private data."""
    return os.environ.get("DEBUG", "").lower() in {"1", "true", "yes", "on"}


def _console_record(record: logging.LogRecord) -> bool | logging.LogRecord:
    """Keep isolated timing warnings in the file. Never hide a missed block budget."""
    if record.levelno != logging.WARNING or record.exc_info:
        return record.levelno >= logging.WARNING or record.name == activity.name
    match record.name, record.args:
        case "roomkit.voice.local", (int(count),) if record.msg == _UNDERRUN:
            if count == 1:
                return False
            message = f"Playback buffer empty, refilling (underrun #{count})"
        case "roomkit.voice.capture", (_, float(ms), int(block), int(count)) if (
            record.msg == _SLOW_CAPTURE
        ):
            if count == 1 and ms < block:
                return False
            message = f"Slow microphone processing ({ms:.1f} ms for a {block} ms block, #{count})"
        case _:
            return True
    # Python 3.12 handler filters can return a replacement specific to this handler.
    brief = copy(record)
    brief.name, brief.msg, brief.args = "audio", message, ()
    return brief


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
    from PySide6.QtCore import QLoggingCategory

    if sys.platform == "darwin":
        directory = Path.home() / "Library" / "Logs" / MAC_DIR_NAME
    else:
        data = os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")
        directory = Path(data) / DIR_NAME / "logs"
    directory.mkdir(parents=True, exist_ok=True)

    debug = debug_enabled()
    # Qt reports non-fatal PNG profile diagnostics as image I/O info, outside
    # Python logging. Leave Qt warnings, errors and the image reader untouched.
    QLoggingCategory.setFilterRules("" if debug else "qt.gui.imageio.info=false")
    console = logging.StreamHandler()
    log = logging.FileHandler(directory / f"{DIR_NAME}.log", mode="w", encoding="utf-8")
    if not debug:
        console.setFormatter(_ConsoleFormatter())
        console.addFilter(_console_record)
        # Keep application context, without SDK traffic, HTTP URLs or per-frame audio logs.
        log.addFilter(
            lambda r: (
                r.levelno >= logging.WARNING
                or r.name.startswith("roomkit_assistant.")
                or r.name == "roomkit_providers.whatsapp.personal.voice.incoming"
            )
        )

    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        handlers=[console, log],
        force=True,
    )
    logging.getLogger("opentelemetry").setLevel(logging.WARNING)
