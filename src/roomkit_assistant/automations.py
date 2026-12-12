"""Edit the same event rules as Settings, without a second set of subscriptions."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from roomkit_assistant import desktop_events as files
from roomkit_assistant import network_events as network
from roomkit_assistant import scheduled_events as reminders
from roomkit_assistant.event_sources import (
    DESTINATION_MODES,
    MODES,
    NEW_CONVERSATIONS,
    PDF_SETTING,
)
from roomkit_assistant.settings import load_setting, save_settings

DOWNLOAD = files.DOWNLOADS_CHANNEL
FOLDER = files.SOURCE_ID
DEVICE = network.SOURCE
TIMER = reminders.SOURCE
TRIGGERS = {
    DOWNLOAD: "A download finishes",
    FOLDER: "A file appears in a folder",
    DEVICE: "A new device appears",
    TIMER: "A reminder is due",
}
_KEYS = {DOWNLOAD: files.DOWNLOADS_SETTING, FOLDER: files.FOLDER_SETTING, DEVICE: network.SETTING}


@dataclass(frozen=True)
class Rule:
    trigger: str
    mode: str = "activity"
    room: str = ""
    folder: str = ""
    pdf_only: bool = False
    reminder: dict | None = None
    instruction: str = ""
    read_file: bool = False
    include_returns: bool = False
    share_model: bool = False
    share_services: bool = False

    @property
    def channel(self) -> str:
        return f"schedule-{self.reminder['id']}" if self.reminder else self.trigger

    def summary(self, rooms: dict[str, str]) -> tuple[str, str, str]:
        title = TRIGGERS[self.trigger]
        info = ""
        if self.reminder:
            title = self.reminder.get("label") or "Scheduled reminder"
            if not reminders.available():
                info = "Scheduling unavailable"
            elif at := reminders.upcoming(self.reminder["when"]):
                info = f"Next · {at:%a, %b %d at %H:%M}"
            else:
                info = "No upcoming reminder"
        elif self.trigger == DEVICE:
            if self.include_returns:
                title = "A device appears or returns"
            if not network.available():
                info = "Network events unavailable"
            elif self.mode == "task":
                shared = []
                if self.share_model:
                    shared.append("make and model")
                if self.share_services:
                    shared.append("advertised services")
                info = "Shared with AI · " + (", ".join(shared) or "alert only")
        elif self.trigger in (DOWNLOAD, FOLDER):
            if self.pdf_only:
                title = "A PDF finishes downloading"
            info = Path(self.folder).name if self.folder else "Downloads"
        action = MODES.get(self.mode, "Choose an action")
        if self.mode in DESTINATION_MODES:
            new = self.mode == "task" and self.room in NEW_CONVERSATIONS
            if not load_setting("conversation_memory") or not (new or self.room in rooms):
                info = "Paused · Choose a saved conversation"
            elif self.mode == "task" and not self.instruction.strip():
                info = "Paused · Enter task instructions"
            elif new:
                action += f" · New conversation · {NEW_CONVERSATIONS[self.room]}"
            else:
                action += f" · {rooms[self.room]}"
        return title, action, info

    def save(self, *, remove: bool = False, previous: Rule | None = None) -> None:
        changes = self._settings(remove=remove)
        if previous and previous.trigger != self.trigger:
            # Moving a rule must not replace a different rule created while editing.
            if self.trigger in _KEYS and load_setting(_KEYS[self.trigger]):
                raise ValueError("Another automation already uses this trigger.")
            changes.update(previous._settings(remove=True))
        save_settings(changes)

    def _settings(self, *, remove: bool) -> dict:
        if self.reminder:
            # Re-read so editing one reminder preserves all of its neighbours.
            entries = json.loads(load_setting(reminders.SETTING))
            key = self.reminder["id"]
            updated = []
            found = False
            for item in entries:
                if isinstance(item, dict) and item.get("id") == key:
                    if not remove:
                        updated.append(self.reminder)
                    found = True
                else:
                    updated.append(item)
            if not found and not remove:
                updated.append(self.reminder)
            return {reminders.SETTING: json.dumps(updated)}
        key = _KEYS[self.trigger]
        changes: dict = {
            key: ("" if remove else self.folder) if self.trigger == FOLDER else not remove,
            f"{key}_mode": self.mode,
            f"{key}_room": self.room if self.mode in DESTINATION_MODES and not remove else "",
            f"{key}_instruction": self.instruction if self.mode == "task" and not remove else "",
        }
        if self.trigger in (DOWNLOAD, FOLDER):
            changes[f"{key}_read_file"] = self.mode == "task" and not remove and self.read_file
        if self.trigger == DEVICE:
            changes[f"{key}_include_returns"] = not remove and self.include_returns
            changes[f"{key}_share_model"] = self.mode == "task" and not remove and self.share_model
            changes[f"{key}_share_services"] = (
                self.mode == "task" and not remove and self.share_services
            )
        if self.trigger == DOWNLOAD:
            changes[files.DOWNLOADS_FOLDER_SETTING] = self.folder
            changes[PDF_SETTING] = self.pdf_only
        return changes


def rules() -> list[Rule]:
    result = []
    for trigger, key in _KEYS.items():
        if not load_setting(key):
            continue
        folder = ""
        if trigger == DOWNLOAD:
            folder = load_setting(files.DOWNLOADS_FOLDER_SETTING)
        elif trigger == FOLDER:
            folder = load_setting(key)
        result.append(
            Rule(
                trigger,
                load_setting(f"{key}_mode"),
                load_setting(f"{key}_room"),
                folder,
                trigger == DOWNLOAD and bool(load_setting(PDF_SETTING)),
                instruction=load_setting(f"{key}_instruction"),
                read_file=trigger in (DOWNLOAD, FOLDER) and load_setting(f"{key}_read_file"),
                include_returns=trigger == DEVICE and load_setting(f"{key}_include_returns"),
                share_model=trigger == DEVICE and load_setting(f"{key}_share_model"),
                share_services=trigger == DEVICE and load_setting(f"{key}_share_services"),
            )
        )
    for item in reminders.definitions(load_setting(reminders.SETTING)):
        result.append(
            Rule(
                TIMER,
                item.get("mode", ""),
                item.get("room", ""),
                reminder=item,
                instruction=item.get("instruction", ""),
            )
        )
    return result
