"""Translate a small, explicit set of agent tools into Microsoft Graph requests."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from roomkit_assistant.microsoft_account import MicrosoftError


@dataclass(frozen=True)
class Operation:
    name: str
    description: str
    required: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def schema(self) -> dict:
        properties = {}
        for key in self.required + self.optional:
            properties[key] = {"type": "string", "maxLength": _limit(key)}
            if key in ("start", "end"):
                properties[key]["description"] = (
                    "ISO 8601 with time zone, e.g. 2026-10-16T13:00:00Z"
                )
        return {
            "type": "object",
            "properties": properties,
            "required": list(self.required),
            "additionalProperties": False,
        }

    def validate(self, args: dict) -> None:
        if not set(self.required) <= args.keys() <= set(self.required + self.optional):
            raise MicrosoftError("Check the required Microsoft tool parameters.")
        for key, value in args.items():
            if not isinstance(value, str) or not value.strip() or len(value) > _limit(key):
                raise MicrosoftError("Provide non-empty text within the Microsoft tool limits.")
            if key.endswith("_id") and not re.fullmatch(r"[a-zA-Z0-9_!+=~\-]+", value):
                raise MicrosoftError("Use the item ID from a Microsoft list result.")
            if key in ("email", "to") and not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+", value):
                raise MicrosoftError("Provide a single email address.")
            if key != "body" and any(not ch.isprintable() for ch in value):
                raise MicrosoftError("Unexpected formatting in Microsoft tool parameters.")


def _limit(key: str) -> int:
    if key == "body":
        return 10000
    return 1024 if key.endswith("_id") else 256


@dataclass(frozen=True)
class Service:
    title: str
    read: str
    extended: str
    readers: tuple[Operation, ...]
    writer: Operation

    def scopes(self, write: bool) -> tuple[str, ...]:
        return tuple(self.extended.split()) if write else (self.read,)


SERVICES = {
    "calendar": Service(
        "Outlook Calendar",
        "Calendars.ReadBasic",
        "Calendars.ReadWrite",
        (
            Operation(
                "list_events",
                "List up to 20 events in the default calendar, next seven days by default.",
                optional=("start", "end"),
            ),
        ),
        Operation(
            "create_event",
            "Create a personal event without inviting anyone.",
            ("subject", "start", "end"),
            ("location",),
        ),
    ),
    "mail": Service(
        "Outlook Mail",
        "Mail.Read",
        "Mail.Read Mail.Send",
        (
            Operation("list_messages", "List the 20 newest Inbox messages with previews."),
            Operation(
                "get_message", "Read a message as plain text using its ID.", ("message_id",)
            ),
        ),
        Operation(
            "send_mail",
            "Send plain text to one recipient after approval.",
            ("to", "subject", "body"),
        ),
    ),
    "onedrive": Service(
        "OneDrive",
        "Files.Read",
        "Files.ReadWrite",
        (
            Operation(
                "list_files",
                "List up to 20 files and folders in OneDrive. Omit folder_id for the root.",
                optional=("folder_id",),
            ),
        ),
        Operation(
            "create_folder",
            "Create a folder in OneDrive. Omit folder_id for the root.",
            ("name",),
            ("folder_id",),
        ),
    ),
    "contacts": Service(
        "Outlook Contacts",
        "Contacts.Read",
        "Contacts.ReadWrite",
        (
            Operation(
                "list_contacts",
                "List up to 20 contacts, optionally by display name prefix.",
                optional=("prefix",),
            ),
        ),
        Operation(
            "create_contact",
            "Add a contact with an email address.",
            ("given_name", "email"),
            ("surname",),
        ),
    ),
    "todo": Service(
        "Microsoft To Do",
        "Tasks.Read",
        "Tasks.ReadWrite",
        (
            Operation("list_task_lists", "List up to 20 Microsoft To Do lists."),
            Operation("list_tasks", "List up to 20 tasks from a To Do list.", ("list_id",)),
        ),
        Operation("create_task", "Add a task to a Microsoft To Do list.", ("list_id", "title")),
    ),
}


def _date(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError):
        raise MicrosoftError("Specify an ISO 8601 date and time with a time zone.") from None


def _interval(args: dict) -> tuple[datetime, datetime]:
    start = _date(args["start"]) if "start" in args else datetime.now(UTC)
    end = _date(args["end"]) if "end" in args else start + timedelta(days=7)
    if not start < end <= start + timedelta(days=366):
        raise MicrosoftError("Choose a positive calendar interval of at most one year.")
    return start, end


def _children(args: dict) -> str:
    if "folder_id" in args:
        return f"/drive/items/{quote(args['folder_id'], safe='')}/children"
    return "/drive/root/children"


def _tasks(args: dict) -> str:
    return f"/todo/lists/{quote(args['list_id'], safe='')}/tasks"


def read_request(name: str, args: dict, *, probe: bool = False) -> tuple[str, dict]:
    """No raw Graph URL, query, filter expression or nextLink from the model."""
    params: dict = {"$top": 1 if probe else 20}
    match name:
        case "list_events":
            start, end = _interval(args)
            path = "/calendar/calendarView"
            fields = "id,subject,start,end,location,isAllDay,isCancelled"
            params.update(startDateTime=start.isoformat(), endDateTime=end.isoformat())
            params["$orderby"] = "start/dateTime"
        case "list_messages":
            path = "/mailFolders/inbox/messages"
            fields = "id,subject,from,receivedDateTime,isRead,bodyPreview"
            params["$orderby"] = "receivedDateTime desc"
        case "get_message":
            path = f"/messages/{quote(args['message_id'], safe='')}"
            fields = "id,subject,from,receivedDateTime,body"
            params = {}
        case "list_files":
            path, fields = _children(args), "id,name,size,folder,lastModifiedDateTime,webUrl"
        case "list_contacts":
            path, fields = "/contacts", "id,displayName,emailAddresses,mobilePhone"
            if prefix := args.get("prefix"):
                escaped = prefix.replace("'", "''")
                params["$filter"] = f"startswith(displayName,'{escaped}')"
        case "list_task_lists":
            path, fields = "/todo/lists", "id,displayName"
        case "list_tasks":
            path, fields = _tasks(args), "id,title,status,dueDateTime,importance"
        case _:
            raise MicrosoftError("Unsupported Microsoft read operation.")
    params["$select"] = "id" if probe else fields
    return path, params


def write_request(name: str, args: dict) -> tuple[str, dict]:
    match name:
        case "create_event":
            start, end = _interval(args)
            event: dict = {"subject": args["subject"]}
            for key, stamp in (("start", start), ("end", end)):
                event[key] = {
                    "dateTime": stamp.replace(tzinfo=None).isoformat(),
                    "timeZone": "UTC",
                }
            if "location" in args:
                event["location"] = {"displayName": args["location"]}
            return "/calendar/events", event
        case "send_mail":
            return "/sendMail", {
                "message": {
                    "subject": args["subject"],
                    "body": {"contentType": "Text", "content": args["body"]},
                    "toRecipients": [{"emailAddress": {"address": args["to"]}}],
                }
            }
        case "create_folder":
            if any(c in args["name"] for c in "/\\") or args["name"] in (".", ".."):
                raise MicrosoftError("Choose a folder name without a path.")
            return _children(args), {
                "name": args["name"],
                "folder": {},
                "@microsoft.graph.conflictBehavior": "fail",
            }
        case "create_contact":
            return "/contacts", {
                "givenName": args["given_name"],
                "surname": args.get("surname", ""),
                "emailAddresses": [{"address": args["email"]}],
            }
        case "create_task":
            return _tasks(args), {"title": args["title"]}
        case _:
            raise MicrosoftError("Unsupported Microsoft write operation.")
