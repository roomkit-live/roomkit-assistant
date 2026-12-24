"""Local file observations for the application's event sources.

roomkit-tools watches the folder and adapts its stream to RoomKit. Only the
application interprets filenames, reads bounded notifications and decides
what to share. A local notification never needs the contents of a file.
"""

from __future__ import annotations

import asyncio
import logging
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from roomkit.models import (
    EventReport,
    InboundMessage,
    TextContent,
)
from roomkit.sources import SourceDelivery, SourceProvider
from roomkit_tools import FolderEventSource, reported_events

from roomkit_assistant.engine_state import EngineState

logger = logging.getLogger(__name__)

# Settings → Integrations → Event sources: finished downloads on or off, and their
# folder (empty for the desktop's Downloads); the event folder (empty: none).
DOWNLOADS_SETTING = "desktop_events_downloads"
DOWNLOADS_FOLDER_SETTING = "desktop_events_downloads_folder"
FOLDER_SETTING = "desktop_events_folder"
SOURCE_ID = "desktop"
DOWNLOADS_CHANNEL = "desktop-downloads"
# How often a folder is read again (roomkit-tools takes 50 to 60,000 ms).
POLL_MS = 1000
# A text file up to this size is the event's text; past it, only its name.
MAX_TEXT_BYTES = 4096
_TEXT_SUFFIXES = frozenset({"", ".txt", ".md"})
# Files a browser or a copy is still writing: their final name follows.
_PARTIAL_SUFFIXES = (".crdownload", ".download", ".part", ".partial", ".tmp")
# A file name's prefix as the event's priority, so that a test can pick one.
_PRIORITIES = (("urgent-", "high"), ("fyi-", "low"))


@dataclass(frozen=True)
class FolderWatch:
    """An unchanged folder keeps its baseline when other settings change."""

    folder: Path
    downloads: bool
    pdf_only: bool
    live_details: bool

    def __call__(self) -> SourceProvider:
        return folder_source(
            self.folder,
            downloads=self.downloads,
            pdf_only=self.pdf_only,
            live_details=self.live_details,
        )


def folder_source(
    folder: Path,
    *,
    downloads: bool = False,
    poll_ms: int = POLL_MS,
    pdf_only: bool = False,
    live_details: bool = True,
) -> SourceProvider:
    """roomkit-tools' events of *folder*, reported as the app's desktop events.

    A new stream starts with the files already there as its baseline.
    A downloads folder waits for a file to stop changing. Only Live reports
    include full download paths or read a small notification file.
    """
    folder = folder.absolute()

    async def open_events() -> FolderEventSource:
        try:
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
            return await FolderEventSource.create(
                folder, wait_for_stable=downloads, poll_interval_ms=poll_ms
            )
        except Exception:
            # RoomKit logs source failures, including the exception message.
            raise RuntimeError("Could not open the event folder") from None

    async def to_message(event: dict[str, Any]) -> InboundMessage | None:
        if pdf_only and not str(event.get("name", "")).lower().endswith(".pdf"):
            return None
        return await asyncio.to_thread(_message, folder, event, downloads, live_details)

    return reported_events(SOURCE_ID, open_events, to_message=to_message)


def _message(
    folder: Path, event: dict[str, Any], downloads: bool, live_details: bool = True
) -> InboundMessage | None:
    """The report of one observed file, None for no event: a hidden file, one
    still being written, or one that is no longer the file observed (its next
    event will tell, once it stops changing)."""
    name, size = event.get("name"), event.get("size_bytes")
    if not isinstance(name, str) or not isinstance(size, int) or not reported_name(name):
        return None
    path = folder / name
    message: InboundMessage | None
    try:
        if downloads:
            # Firefox writes an empty file under the final name beside
            # <name>.part until it is done.
            if not size or os.path.lexists(folder / (name + ".part")):
                return None
            if not _still(path.lstat(), size):
                return None
            message = _download(path, live_details)
        else:
            if not live_details and not _still(path.lstat(), size):
                return None
            message = _notification(path, size, live_details)
    except OSError:
        return None  # gone since it was observed
    if message is not None:
        logger.info("Desktop event reported")
    return message


def reported_name(name: str) -> bool:
    """A plain file name directly in the folder: no hidden file, none a
    browser or a copy is still writing."""
    separators = [sep for sep in (os.sep, os.altsep) if sep]
    return (
        bool(name)
        and not any(sep in name for sep in separators)
        and not name.startswith(".")
        and not name.lower().endswith(_PARTIAL_SUFFIXES)
    )


def _still(info: os.stat_result, size: int) -> bool:
    """Whether *info* is still the regular file observed at *size* bytes."""
    return stat.S_ISREG(info.st_mode) and info.st_size == size


def _notification(path: Path, size: int, live_details: bool) -> InboundMessage | None:
    try:
        text = _text_of(path, size) if live_details else ""
    except PermissionError:
        text = ""
    if text is None:
        return None
    return InboundMessage(
        channel_id=SOURCE_ID,
        sender_id=SOURCE_ID,
        content=TextContent(body=text or f"A new file appeared: {path.name}"),
        report=EventReport(
            source=SOURCE_ID,
            kind="notification" if text else "file_created",
            priority=_priority(path.name),
        ),
        metadata={"file": path.name},
    )


def _download(path: Path, live_details: bool) -> InboundMessage:
    metadata = {"file": path.name}
    text = f"A download finished: {path.name}"
    if live_details:
        # Only a Live tool call needs the absolute path.
        metadata["path"] = str(path.absolute())
        text += f", at {metadata['path']}."
    return InboundMessage(
        channel_id=DOWNLOADS_CHANNEL,
        sender_id=SOURCE_ID,
        content=TextContent(body=text),
        report=EventReport(source=SOURCE_ID, kind="files.download_finished"),
        metadata=metadata,
    )


def _priority(name: str) -> Any:
    lowered = name.lower()
    return next((p for prefix, p in _PRIORITIES if lowered.startswith(prefix)), "normal")


def _text_of(path: Path, size: int) -> str | None:
    """The text of a small text file, "" for any other file, None when the
    file is no longer the one observed. Read from one regular file, never
    through a link, checked on its open descriptor and bounded."""
    if path.suffix.lower() not in _TEXT_SUFFIXES or size > MAX_TEXT_BYTES:
        return "" if _still(path.lstat(), size) else None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as stream:
        opened, named = os.fstat(stream.fileno()), path.lstat()
        # Windows has no O_NOFOLLOW: a link opened there is told by its name,
        # which is not the file that was opened.
        if not _still(opened, size) or not os.path.samestat(opened, named):
            return None
        data = stream.read(MAX_TEXT_BYTES + 1)
    return data.decode("utf-8", errors="replace").strip() if len(data) <= MAX_TEXT_BYTES else ""


def summary(text: str, limit: int = 120) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def default_downloads() -> Path | None:
    """The desktop's Downloads folder; None where it has none (Qt answers the
    home folder itself for a location the desktop lacks)."""
    from PySide6.QtCore import QStandardPaths

    found = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    home = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.HomeLocation)
    if found in ("", ".", home) or Path(found) == Path.home():
        return None
    return Path(found)


def chosen_sources(read: Callable[[str], Any] | None = None) -> tuple[Path | None, Path | None]:
    """The event folder and the downloads folder the user turned on, None for
    each that is off; *read* gives one setting (``settings.load_setting``,
    which reads no secret)."""
    if read is None:
        from roomkit_assistant.settings import load_setting

        read = load_setting
    folder = str(read(FOLDER_SETTING) or "").strip()
    downloads = None
    if read(DOWNLOADS_SETTING):
        chosen = str(read(DOWNLOADS_FOLDER_SETTING) or "").strip()
        downloads = Path(chosen).expanduser() if chosen else default_downloads()
    return (Path(folder).expanduser() if folder else None), downloads


def decide(engine: Any, message: InboundMessage) -> SourceDelivery | None:
    """The integrator's decision for one desktop event (RFC §6.5): to the
    live session's agent after the speech under way, a ``low`` one silent;
    nothing outside a Live session."""
    if (
        engine.state != EngineState.ACTIVE
        or engine.is_text
        or engine._session is None
        or engine.in_call
    ):
        logger.info("Desktop event skipped because there is no active voice session")
        return None
    silent = message.report is not None and message.report.priority == "low"
    # The Voice Channel's agent is its AIChannel, which a report names; a
    # realtime session is the agent a delivery tells, with no address. A
    # silent report asks no agent at all.
    realtime = engine._ai_channel is None
    return SourceDelivery(
        room_id=engine._room_id,
        addressed_to=None if realtime or silent else ["ai"],
        strategy="wait_for_idle",
        silent=silent,
    )
