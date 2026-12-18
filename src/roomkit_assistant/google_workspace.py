"""Google Workspace services and the permissions RoomKit may offer an agent.

Only the exact Google endpoint for each service may receive an account token.
Tool lists are public and independent of grants. Keep new tools off until we
have checked their effects and scopes against the Workspace MCP reference.
"""

from __future__ import annotations

from dataclasses import dataclass

from roomkit_assistant.google_account import GoogleError

_SCOPE = "https://www.googleapis.com/auth/"


@dataclass(frozen=True)
class Service:
    title: str
    read: str
    readers: str
    write: str = ""
    writers: str = ""

    def scopes(self, writable: bool) -> tuple[str, ...]:
        names = self.read.split()
        if writable:
            names += self.write.split()
        return tuple(_SCOPE + name for name in names)

    def allows(self, tool: str, writable: bool) -> bool:
        return tool in self.readers.split() or (writable and tool in self.writers.split())


SERVICES = {
    "calendar": Service(
        "Calendar",
        "calendar.calendarlist.readonly calendar.events.freebusy calendar.events.readonly",
        "get_event list_calendars list_events search_events suggest_time",
        "calendar.events",
        "create_event delete_event respond_to_event update_event",
    ),
    "gmail": Service(
        "Gmail",
        "gmail.readonly",
        "get_draft get_message get_thread list_drafts list_filters list_labels search_threads",
        "gmail.compose gmail.modify gmail.settings.basic",
        "apply_sensitive_message_label apply_sensitive_thread_label create_draft create_filter "
        "create_label forward label_message label_thread mark_message_spam mark_thread_spam "
        "reply send_message trash_message trash_thread unlabel_message unlabel_thread "
        "unmark_message_spam unmark_thread_spam untrash_message untrash_thread update_draft "
        "update_label update_message_labels",
    ),
    "drive": Service(
        "Drive",
        "drive.readonly",
        "download_file_content get_file_metadata get_file_permissions get_shared_drive_metadata "
        "list_file_revisions list_recent_files list_shared_drives read_file_content search_files",
        "drive.file",
        "add_comment_reply copy_file create_file request_access resolve_comment_thread share_file "
        "trash_file update_file upload_file_revision",
    ),
    "docs": Service(
        "Docs",
        "documents.readonly",
        "read_doc",
        "documents",
        "update_doc",
    ),
    "sheets": Service(
        "Sheets",
        "spreadsheets.readonly",
        "get_spreadsheet get_values",
        "spreadsheets",
        "append_values batch_clear_values copy_sheet_to_another_spreadsheet insert_dimension "
        "update_formulas update_spreadsheet update_values",
    ),
    "slides": Service(
        "Slides",
        "presentations.readonly",
        "read_presentation read_slide_page read_slide_page_thumbnail",
        "presentations",
        "update_presentation",
    ),
    "chat": Service(
        "Chat",
        "chat.spaces.readonly chat.memberships.readonly chat.messages.readonly",
        "list_memberships list_messages search_conversations search_messages",
        "chat.messages.create chat.users.readstate chat.users.spacesettings chat.memberships "
        "chat.messages.reactions.create chat.spaces.create",
        "add_membership add_reaction create_conversation mark_as_read mark_as_unread "
        "remove_membership send_message update_membership update_notification_settings "
        "get_notification_settings",
    ),
    "tasks": Service(
        "Tasks",
        "tasks.readonly",
        "get_task list_task_lists list_tasks",
        "tasks",
        "complete_task create_task create_task_list delete_task move_task uncomplete_task "
        "undelete_task update_task update_task_list",
    ),
    "people": Service(
        "People",
        "contacts.readonly userinfo.profile",
        "get_user_profile search_contacts",
        "directory.readonly",
        "search_directory_people",
    ),
}


def endpoint(service: str) -> str:
    host = "people" if service == "people" else f"{service}mcp"
    return f"https://{host}.googleapis.com/mcp/v1"


ENDPOINTS = {endpoint(key): key for key in SERVICES}
ENDPOINTS.update({endpoint(k) + "self": k for k in SERVICES if k != "people"})


def requested_scopes(selection: dict[str, bool]) -> tuple[str, ...]:
    return tuple(
        sorted({s for key, write in selection.items() for s in SERVICES[key].scopes(write)})
    )


def servers(account_id: str, selection: dict[str, bool]) -> list[dict]:
    """Stable per-account IDs for the desktop agent permissions editor."""
    return [
        {
            "id": f"google-{account_id}-{key}",
            "name": f"Google {SERVICES[key].title}",
            "transport": "streamable_http",
            "auth": "google",
            "url": endpoint(key),
            "google_account": account_id,
            "google_extended": extended,
            "skills": False,
            "instructions": False,
        }
        for key, extended in selection.items()
    ]


def service_for(server: dict) -> str:
    key = ENDPOINTS.get(str(server.get("url", "")), "")
    if server.get("transport") != "streamable_http" or not key:
        raise GoogleError("Google Workspace requires an official Streamable HTTP endpoint.")
    return key
