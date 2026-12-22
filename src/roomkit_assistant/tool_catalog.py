"""The app's own tools as Settings → Tools & Skills lists them, and which
the user turned off.

Every tool the app serves itself (the built-ins, the desktop, files and web
tools of roomkit-tools, memory, drawing) has an entry here, by the name the
model reads. The ``disabled_tools`` JSON array records explicit opt-outs.
Home control also requires an endpoint-specific grant and starts unchecked.
The engine omits disabled tools and refuses calls to them. MCP servers
and CLI tools keep their own switches on their tabs.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

SETTING = "disabled_tools"
VIEW_TOOLS = ("show_ui", "update_ui", "dismiss_ui")


@dataclass(frozen=True)
class ToolEntry:
    name: str
    group: str
    label: str
    description: str


# In the order the tab shows them.
CATALOG: tuple[ToolEntry, ...] = (
    ToolEntry(
        "get_current_date", "Information", "Date", "Weekday, ISO week and quarter (get_date_info)"
    ),
    ToolEntry("get_current_time", "Information", "World clock", "Local time or up to four cities"),
    ToolEntry(
        "convert_time", "Information", "Convert time", "Compare a specific time between zones"
    ),
    ToolEntry("get_roomkit_info", "Information", "About roomkit", "What roomkit is."),
    ToolEntry("end_conversation", "Conversation", "Hang up", "End the conversation."),
    ToolEntry(
        "manage_checklist",
        "Conversation",
        "Lists",
        "Create, edit and check off shopping or packing lists in this conversation.",
    ),
    ToolEntry(
        "list_notifications",
        "Conversation",
        "Watch notifications",
        "Share saved alerts and search matches with the model on request.",
    ),
    ToolEntry(
        "manage_automations",
        "Conversation",
        "Scheduled skills",
        "Choose a supported search or briefing in Skills. Enable Assistant cards for changes.",
    ),
    ToolEntry(
        "manage_watches",
        "Conversation",
        "Follow-ups",
        "Share saved checks with the model on request. Review changes on this device.",
    ),
    ToolEntry(
        "manage_recipe",
        "Conversation",
        "Recipes",
        "Follow a recipe, check ingredients and move between steps by voice or touch.",
    ),
    ToolEntry(
        "show_card",
        "Conversation",
        "Assistant cards",
        "Show music, timers, forecasts and other results on the full-screen home.",
    ),
    ToolEntry(
        "show_ui",
        "Conversation",
        "Interactive views",
        "Show forms and choices in chat, Voice Channel or Gemini Live (except Duplex).",
    ),
    ToolEntry(
        "update_ui",
        "Conversation",
        "Update interactive views",
        "Edit the current view or replace it with the next question.",
    ),
    ToolEntry(
        "dismiss_ui",
        "Conversation",
        "Dismiss interactive views",
        "Close the current interactive view.",
    ),
    ToolEntry(
        "start_conversation_task",
        "Conversation",
        "Continue after Live",
        "Start written tasks by voice that keep running after Live ends.",
    ),
    ToolEntry(
        "task_progress",
        "Conversation",
        "Task progress",
        "Check recent actions, plans and pending approvals for tasks in this conversation.",
    ),
    ToolEntry(
        "steer_task",
        "Conversation",
        "Update a running task",
        "Send a new instruction to one active task in this conversation.",
    ),
    ToolEntry("list_attitudes", "Conversation", "List attitudes", "The attitude presets."),
    ToolEntry("set_attitude", "Conversation", "Change attitude", "Switch to another manner."),
    ToolEntry(
        "name_speaker",
        "Conversation",
        "Name voices",
        "Give a voice the name it introduces itself with (speaker identification).",
    ),
    ToolEntry(
        "recall_conversations",
        "Memory",
        "Earlier conversations",
        "Find what was said in earlier conversations (memory on).",
    ),
    ToolEntry(
        "generate_image",
        "Images",
        "Draw",
        "Draw an image or change one (Images tab).",
    ),
    ToolEntry(
        "get_desktop_context",
        "Desktop",
        "Read context in Realtime",
        "Only when sharing is enabled below. Read the shared app, site and recent activity.",
    ),
    ToolEntry("screen_capture", "Desktop", "Screen", "Look at the screen."),
    ToolEntry("camera_list", "Desktop", "Cameras", "The cameras a photo can be taken with."),
    ToolEntry("camera_capture", "Desktop", "Photo", "Take a photo with the camera."),
    ToolEntry("active_window", "Desktop", "Window in front", "Name the window in front."),
    ToolEntry("selected_text", "Desktop", "Selection", "Read the selected text."),
    ToolEntry("clipboard_read", "Desktop", "Read the clipboard", "What was copied."),
    ToolEntry("clipboard_write", "Desktop", "Copy", "Put text on the clipboard."),
    ToolEntry("clipboard_paste", "Desktop", "Paste", "Paste text where you type."),
    ToolEntry("audio_volume", "Desktop", "Volume", "Set the volume, mute."),
    ToolEntry("media_control", "Desktop", "Media keys", "Play, pause, next, previous."),
    ToolEntry("timer_start", "Desktop", "Start a timer", "Ring after a while."),
    ToolEntry("timer_list", "Desktop", "List timers", "The timers running."),
    ToolEntry("timer_pause", "Desktop", "Pause a timer", "Keep the remaining time."),
    ToolEntry("timer_resume", "Desktop", "Resume a timer", "Continue a paused countdown."),
    ToolEntry("timer_cancel", "Desktop", "Cancel a timer", "Stop a timer."),
    ToolEntry("app_list", "Desktop", "List applications", "The installed applications."),
    ToolEntry("app_open", "Desktop", "Open", "Open an application or a web page."),
    ToolEntry("list", "Files", "List folders", "What a folder holds."),
    ToolEntry("read", "Files", "Read files", "A text file's lines."),
    ToolEntry("pdf_read", "Files", "Read PDFs", "A PDF's text, page by page."),
    ToolEntry("move", "Files", "Move", "Move or rename a file or a folder, never overwriting."),
    ToolEntry("copy", "Files", "Copy", "Copy a file or a folder, never overwriting."),
    ToolEntry("make_directory", "Files", "New folder", "Make a folder."),
    ToolEntry("trash", "Files", "Move to the Trash", "Nothing is deleted for good."),
    ToolEntry(
        "network_devices",
        "Local network",
        "List devices",
        "Find devices that announce themselves, such as speakers, TVs and printers.",
    ),
    ToolEntry(
        "network_check",
        "Local network",
        "Check network settings",
        "Review what devices announce and explain settings worth checking.",
    ),
    ToolEntry(
        "whatsapp_find_contact",
        "Contacts",
        "Search WhatsApp contacts",
        "Load contacts automatically for name searches. Only you see the matches.",
    ),
    ToolEntry(
        "send_message",
        "Messages",
        "Send messages",
        "Review the exact text and choose a recipient to approve each send.",
    ),
    ToolEntry("telephony_call", "Calls", "Call", "Choose a number to approve and place a call."),
    ToolEntry(
        "telephony_get_call_status",
        "Calls",
        "Call status",
        "Read the outcome in this conversation.",
    ),
    ToolEntry("telephony_hangup", "Calls", "Hang up", "Stop the call or cancel dialing."),
    ToolEntry(
        "telephony_send_dtmf", "Calls", "Telephone menus", "Send keypad tones. Never enter a PIN."
    ),
    ToolEntry(
        "telephony_blind_transfer",
        "Calls",
        "Blind transfer",
        "Transfer without consultation. Requires SIP REFER.",
    ),
    ToolEntry("get_home_status", "Smart home", "Device status", "Read reported device states"),
    ToolEntry(
        "control_home_device",
        "Smart home",
        "Control lights and switches",
        "Power, brightness, color and white temperature by voice, chat and touch",
    ),
    ToolEntry("get_agenda", "Calendar and reminders", "Daily agenda", "Read events for a day"),
    ToolEntry(
        "get_reminders", "Calendar and reminders", "Open reminders", "Read incomplete reminders"
    ),
    ToolEntry(
        "get_route", "Maps", "Travel estimates", "Driving, walking and cycling time and distance"
    ),
    ToolEntry(
        "get_weather", "Weather", "Weather and forecasts", "Current conditions and local forecasts"
    ),
    ToolEntry("web_search", "Web", "Search the web", "Look something up on the web."),
    ToolEntry("web_fetch", "Web", "Read web pages", "A page's text, from its address."),
)

# Reserve names even when the provider is absent or the tool is turned off.
# get_date_info replaces the older get_current_date setting. The project
# model picker is available only to sessions with a coding agent.
APP_TOOL_NAMES = frozenset(entry.name for entry in CATALOG) | {
    "get_date_info",
    "coding_task_models",
}

NETWORK_TOOL_NAMES = ("network_devices", "network_check")
PHONE_TOOLS = (
    "whatsapp_find_contact",
    "send_message",
    "telephony_call",
    "telephony_get_call_status",
    "telephony_hangup",
    "telephony_send_dtmf",
    "telephony_blind_transfer",
)

COMMUNICATION_GROUPS = frozenset({"Calls", "Messages", "Contacts"})
GROUPS: tuple[str, ...] = tuple(dict.fromkeys(entry.group for entry in CATALOG))


_GROUP_OF = {entry.name: entry.group for entry in CATALOG}


def group_of(name: str) -> str:
    """The group *name* is listed under, "" for a tool not the app's own."""
    return _GROUP_OF.get("get_current_date" if name == "get_date_info" else name, "")


def disabled_tools(settings: dict[str, Any]) -> frozenset[str]:
    """The names the user turned off; a value that does not parse turns nothing off."""
    raw = settings.get(SETTING, "[]")
    try:
        names = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return frozenset()
    if not isinstance(names, list):
        return frozenset()
    return frozenset(name for name in names if isinstance(name, str))


def stored(disabled: set[str] | frozenset[str]) -> str:
    """The setting's value for *disabled*, in the catalogue's order (stable
    for the same choice), names the catalogue does not know kept after."""
    known = [entry.name for entry in CATALOG if entry.name in disabled]
    return json.dumps(known + sorted(set(disabled) - set(known)))


def offered(tools: list[dict[str, Any]], settings: dict[str, Any]) -> list[dict[str, Any]]:
    """*tools* without those the user turned off."""
    off = disabled_tools(settings)
    return [tool for tool in tools if tool.get("name") not in off]
