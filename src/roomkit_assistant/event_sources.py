"""App-owned event sources and the user's delivery choices.

An attachment belongs to the app's current RoomKit. Live-only rules take a
fresh baseline for each voice session. Other rules stay attached across turns,
hangups and window closure. Only an explicit task rule starts written work.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import Any

from PySide6.QtCore import QObject, Signal
from roomkit.channels import WebSocketChannel
from roomkit.models import EventType, HookExecution, HookTrigger, InboundMessage
from roomkit.sources import SourceDelivery, SourceProvider

from roomkit_assistant import desktop_events as desktop
from roomkit_assistant import desktop_profiles
from roomkit_assistant import network_events as network
from roomkit_assistant import scheduled_events as scheduled
from roomkit_assistant.conversation_tasks import TaskEvent
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.settings import load_setting

logger = logging.getLogger(__name__)

# A local, in-process transport for silent reports in a saved conversation.
# No socket, participant, model or user turn is opened.
EVENT_CHANNEL = "event-log"
MODES = {
    "live": "Live only",
    "activity": "Keep in Activity",
    "notify": "Notify me",
    "save": "Save silently",
    "save_notify": "Save and notify",
    "task": "Run a task",
}
SAVE_MODES = {"save", "save_notify"}
DESTINATION_MODES = SAVE_MODES | {"task"}
NEW_ROOM = "@new"
LIVE_ROOM = "@new:live"
ANNOUNCE_ROOM = "@new:announce"
NEW_CONVERSATIONS = {
    NEW_ROOM: "Text",
    LIVE_ROOM: "Audio · Start Live",
    ANNOUNCE_ROOM: "Audio · Announce result",
}
PDF_SETTING = "desktop_events_downloads_pdf_only"


@dataclass(frozen=True)
class Observation:
    """The minimum needed for the Activity drawer. No raw event or file contents."""

    channel: str
    title: str
    detail: str
    room: str
    received: datetime = field(default_factory=datetime.now)
    device_summary: str = field(default="", repr=False)
    note: str = ""
    watch_id: str = ""

    @property
    def display_detail(self) -> str:
        return self.device_summary or self.detail


@dataclass(frozen=True)
class SourceRule:
    channel: str
    open_source: Callable[[], SourceProvider]
    mode: str
    room: str = ""
    title: str = ""
    notice: str = ""
    instruction: str = ""
    read_file: bool = False
    audio: str = ""


def configured_sources(read: Callable[[str], Any] = load_setting) -> list[SourceRule]:
    """Only enabled sources. An invalid destination never falls back to Live."""
    folder, downloads = desktop.chosen_sources(read)
    rules: list[SourceRule] = []

    def add(
        channel: str,
        factory: Callable[[], SourceProvider],
        mode: str,
        room: str,
        title: str,
        notice: str = "",
        *,
        instruction: str = "",
        read_file: bool = False,
    ) -> None:
        if mode not in MODES:
            return
        if mode in DESTINATION_MODES and (not room or not read("conversation_memory")):
            return
        if mode == "task" and (not isinstance(instruction, str) or not instruction.strip()):
            return
        if room in NEW_CONVERSATIONS and mode in SAVE_MODES:
            return
        audio = room if mode == "task" and room in (LIVE_ROOM, ANNOUNCE_ROOM) else ""
        rules.append(
            SourceRule(
                channel,
                factory,
                mode,
                room if mode in DESTINATION_MODES and room not in NEW_CONVERSATIONS else "",
                title,
                notice,
                instruction.strip() if mode == "task" else "",
                mode == "task" and audio != LIVE_ROOM and read_file,
                audio,
            )
        )

    for path, setting, channel in (
        (folder, desktop.FOLDER_SETTING, desktop.SOURCE_ID),
        (downloads, desktop.DOWNLOADS_SETTING, desktop.DOWNLOADS_CHANNEL),
    ):
        if path is None:
            continue
        mode = read(f"{setting}_mode")
        room = str(read(f"{setting}_room") or "")
        finished = channel == desktop.DOWNLOADS_CHANNEL
        factory = desktop.FolderWatch(
            path,
            downloads=finished,
            pdf_only=finished and bool(read(PDF_SETTING)),
            live_details=mode == "live",
        )
        add(
            channel,
            factory,
            mode,
            room,
            "Download finished" if finished else "New file",
            instruction=read(f"{setting}_instruction") if mode == "task" else "",
            read_file=mode == "task" and read(f"{setting}_read_file") is True,
        )
    if read(network.SETTING) and network.available():
        mode = read(f"{network.SETTING}_mode")
        if mode != "live":
            add(
                network.SOURCE,
                network.DeviceWatch(
                    include_returns=read(f"{network.SETTING}_include_returns") is True,
                    grace_period_ms=network.grace_period_ms(read(network.GRACE_SETTING)),
                    share_model=mode == "task" and read(f"{network.SETTING}_share_model") is True,
                    share_services=mode == "task"
                    and read(f"{network.SETTING}_share_services") is True,
                ),
                mode,
                read(f"{network.SETTING}_room"),
                "New device",
                network.NOTICE,
                instruction=read(f"{network.SETTING}_instruction") if mode == "task" else "",
            )
    for item in scheduled.definitions(read(scheduled.SETTING)):
        # A reminder never opens Live.
        mode = item.get("mode", "")
        if mode == "live" or scheduled.upcoming(item["when"]) is None:
            continue
        reminder = scheduled.Reminder(
            item["id"], desktop.summary(item.get("label", "")) or "Scheduled event", item["when"]
        )
        add(
            reminder.channel,
            reminder,
            mode,
            item.get("room", ""),
            "Reminder",
            reminder.label,
            instruction=item.get("instruction", ""),
        )
    return rules


class EventSources(QObject):
    """One subscription per source. Only committed reports enter the chat."""

    observed = Signal(object)
    notification = Signal(str, str)
    recorded = Signal(str, str)  # destination room, display text

    def __init__(
        self,
        engine: Any,
        saved_room: Callable[[str], bool],
        run_task: Callable[[SourceRule, TaskEvent], tuple[str, str]] | None = None,
    ) -> None:
        super().__init__()
        self._engine = engine
        self._saved_room = saved_room
        self._run_task = run_task
        self._kit: Any = None
        self._rules: list[SourceRule] = []
        self._attached: dict[str, tuple[SourceRule, Any]] = {}
        self._running = False
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Future[None]] = set()

    def start(self) -> None:
        if not self._running:
            self._running = True
            self._engine.state_changed.connect(self._on_state)
            self.apply()

    def active(self, rule: SourceRule) -> bool:
        """A delayed announcement needs the same rule to still be enabled."""
        return self._running and rule in self._rules

    def apply(self) -> None:
        """Reload only after Settings closes. Reuse unchanged watchers."""
        if self._running:
            self._rules = []
            for rule in configured_sources():
                try:
                    if rule.room and not self._saved_room(rule.room):
                        continue
                except sqlite3.Error:
                    self.notification.emit("Event sources", "Saved conversations are unavailable.")
                    continue
                self._rules.append(rule)
            self._schedule()

    def _on_state(self, state: str) -> None:
        if state in (
            EngineState.ACTIVE,
            EngineState.IDLE,
            EngineState.ERROR,
            EngineState.STOPPING,
        ):
            self._schedule()

    def _schedule(self) -> None:
        if self._running and (self._rules or self._attached):
            task = asyncio.ensure_future(self.sync())
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    def _wanted(self) -> dict[str, tuple[SourceRule, Any]]:
        engine = self._engine
        wanted = {}
        for rule in self._rules:
            session = None
            if rule.mode == "live":
                if engine.state != EngineState.ACTIVE or engine.is_text or engine.in_call:
                    continue
                session = engine._session_kit
                if session is None or session.detached:
                    continue
            wanted[rule.channel] = (rule, session)
        return wanted

    def _bind(self, kit: Any) -> None:
        """Engine closes a replaced kit, including its channels, hooks and sources."""
        self._attached.clear()
        self._kit = kit
        kit.register_channel(WebSocketChannel(EVENT_CHANNEL))
        kit.hook(HookTrigger.AFTER_BROADCAST, HookExecution.ASYNC, name="app:event_reports")(
            self._shown
        )

        @kit.on("source_error")
        async def source_error(event: Any) -> None:
            if (
                self._running
                and kit is self._engine._kit
                and event.data.get("attempt") == 1
                and any(rule.channel == event.channel_id for rule in self._rules)
            ):
                self.notification.emit("Event sources", "Cannot start an event source. Retrying…")

    async def sync(self) -> None:
        """Serialize setting changes, kit replacements and rapid session changes."""
        async with self._lock:
            if not self._running:
                return
            try:
                await self._sync_sources()
            except Exception:
                logger.exception("Could not update event sources")
                self.notification.emit("Event sources", "Could not update event sources.")

    async def _sync_sources(self) -> None:
        if self._wanted():
            kit = await self._engine.event_kit()
            if kit is None or not self._running:
                return
            if self._kit is not kit:
                self._bind(kit)
        # Preparing a kit can wait for a previous conversation's work to end.
        wanted = self._wanted()
        for channel, attached in list(self._attached.items()):
            if wanted.get(channel) != attached:
                await self._detach(channel)
        for channel, (rule, session) in wanted.items():
            if channel in self._attached or not self._running or rule not in self._rules:
                continue
            try:
                factory = rule.open_source
                source = (
                    factory(notify=self.notification.emit)
                    if isinstance(factory, network.DeviceWatch)
                    else factory()
                )
                await self._kit.attach_source(
                    channel,
                    source,
                    delivery=partial(self._route, rule, session, self._kit),
                )
                self._attached[channel] = (rule, session)
            except Exception:
                logger.exception("Could not attach event source %s", channel)
                self.notification.emit("Event sources", "An event source could not start.")

    async def _route(
        self, rule: SourceRule, session: Any, kit: Any, message: InboundMessage
    ) -> SourceDelivery | None:
        if not self._running or kit is not self._engine._kit or rule not in self._rules:
            return None
        if rule.mode == "live":
            if session is not self._engine._session_kit or session.detached:
                return None
            return desktop.decide(self._engine, message)
        if rule.room and not self._saved_room(rule.room):
            return None
        # Keep device names, file paths and contents out of Activity and the lock screen.
        filename = str(message.metadata.get("file", ""))
        title = rule.title
        text = desktop.summary(rule.notice or filename)
        if (
            rule.channel == network.SOURCE
            and message.report
            and message.report.kind == "device_returned"
        ):
            title, text = "Device returned", network.RETURN_NOTICE
        room = rule.room
        device_summary = ""
        note = ""
        if rule.mode == "task" and self._run_task is not None:
            path = None
            labels = None
            if isinstance(rule.open_source, network.DeviceWatch):
                labels = message.metadata.get("device_labels", {})
                device_summary = rule.open_source.task_summary(labels)
            if isinstance(rule.open_source, desktop.FolderWatch):
                if not desktop.reported_name(filename):
                    return None
                if rule.read_file:
                    path = rule.open_source.folder / filename
            try:
                event = TaskEvent(
                    title, text, path, device_labels=labels, device_summary=device_summary
                )
                room, note = self._run_task(rule, event)
            except (ValueError, sqlite3.Error, RuntimeError) as exc:
                reason = str(exc)
                if reason not in (desktop_profiles.MISSING, desktop_profiles.NOT_SAVED):
                    reason = "Could not start the task. Check the rule."
                self.notification.emit("Event sources", reason)
        self.observed.emit(
            Observation(rule.channel, title, text, room, device_summary=device_summary, note=note)
        )
        if rule.mode in ("notify", "save_notify"):
            self.notification.emit(title, text)
        if rule.mode not in SAVE_MODES or self._engine._kit_store is None:
            return None
        if not await kit.store.room_exists(rule.room):
            return None
        # A foreground session can remove old bindings. Add just this transport
        # without changing any of the room's current channels or speakers.
        if await kit.store.get_binding(rule.room, EVENT_CHANNEL) is None:
            await kit.attach_channel(rule.room, EVENT_CHANNEL)
        if not self._running or rule not in self._rules or kit is not self._engine._kit:
            return None
        return SourceDelivery(room_id=rule.room, channel_id=EVENT_CHANNEL, silent=True)

    async def _shown(self, event: Any, context: Any) -> None:
        if event.type != EventType.REPORT or not self._running:
            return
        source = event.metadata.get("report", {}).get("source")
        if source not in (desktop.SOURCE_ID, scheduled.SOURCE, network.SOURCE):
            return
        text = desktop.summary(getattr(event.content, "body", "") or "")
        if event.source.channel_id == EVENT_CHANNEL:
            if event.metadata.get("silent") and self._saved_room(event.room_id):
                self.recorded.emit(event.room_id, text)
        elif (
            source == desktop.SOURCE_ID
            and event.room_id == self._engine._room_id
            and self._engine.state == EngineState.ACTIVE
            and not self._engine.is_text
        ):
            label = "Desktop event (silent)" if event.metadata.get("silent") else "Desktop event"
            self._engine._safe_emit(self._engine.session_notice, f"{label}: {text}")

    async def _detach(self, channel: str) -> None:
        self._attached.pop(channel, None)
        if self._kit is self._engine._kit and channel in self._kit.list_sources():
            await self._kit.detach_source(channel)

    async def forget(self, room: str) -> None:
        """Drain the room's writers before history deletes the room."""
        self._rules = [rule for rule in self._rules if rule.room != room]
        await self.sync()

    async def stop(self) -> None:
        if self._running:
            self._running = False
            self._engine.state_changed.disconnect(self._on_state)
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        async with self._lock:
            for channel in list(self._attached):
                await self._detach(channel)
