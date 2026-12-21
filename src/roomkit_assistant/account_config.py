"""Stable account permissions, independent of the MCP server catalogue."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass

from roomkit_assistant.mcp_config import parse_mcp_servers

SETTING = "account_tools"
GRAPH = "https://graph.microsoft.com/v1.0/me"


@dataclass(frozen=True)
class Service:
    title: str
    read: str
    extended: str

    def scopes(self, write: bool) -> tuple[str, ...]:
        return tuple(self.extended.split()) if write else (self.read,)


# OAuth consent belongs to the desktop host. Operations live in roomkit-tools.
SERVICES = {
    "calendar": Service("Outlook Calendar", "Calendars.ReadBasic", "Calendars.ReadWrite"),
    "mail": Service("Outlook Mail", "Mail.Read", "Mail.Read Mail.Send"),
    "onedrive": Service("OneDrive", "Files.Read", "Files.ReadWrite"),
    "contacts": Service("Outlook Contacts", "Contacts.Read", "Contacts.ReadWrite"),
    "todo": Service("Microsoft To Do", "Tasks.Read", "Tasks.ReadWrite"),
}


RESERVED = ("apple_mail_", "mcp__apple_mail__", "mcp__microsoft_") + tuple(
    f"microsoft_{service}_" for service in SERVICES
)
_LEGACY_GRANT = re.compile(
    r"mcp:(?:apple-mail-[0-9a-f]{32}|microsoft-[0-9a-f]{32}-(?:" + "|".join(SERVICES) + "))"
)


def upgrade_grants(keys: tuple[str, ...]) -> tuple[str, ...]:
    """Only the old generated, connection-bound IDs change namespace."""
    return tuple("account:" + key[4:] if _LEGACY_GRANT.fullmatch(key) else key for key in keys)


def microsoft_services(account_id: str, selection: dict[str, bool]) -> list[dict]:
    return [
        {
            "id": f"microsoft-{account_id}-{key}",
            "name": f"Microsoft · {SERVICES[key].title}",
            "provider": "microsoft",
            "account_id": account_id,
            "service": key,
            "write": extended,
        }
        for key, extended in selection.items()
    ]


def apple_service() -> dict:
    return {"id": "apple-mail-" + uuid.uuid4().hex, "provider": "apple", "name": "Apple Mail"}


def configured(cfg: dict) -> bool:
    if cfg.get("enabled", True) is not True:
        return False
    key = cfg.get("service")
    account = cfg.get("account_id")
    if cfg.get("provider") == "apple":
        return re.fullmatch(r"apple-mail-[0-9a-f]{32}", str(cfg.get("id"))) is not None
    return (
        cfg.get("provider") == "microsoft"
        and isinstance(key, str)
        and key in SERVICES
        and isinstance(account, str)
        and bool(account)
        and cfg.get("id") == f"microsoft-{account}-{key}"
        and type(cfg.get("write")) is bool
    )


def entries(raw: object) -> list[dict]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if not isinstance(raw, list):
        return []
    return [row for row in raw if isinstance(row, dict)]


def enabled(raw: object) -> list[dict]:
    rows = [row for row in entries(raw) if configured(row)]
    ids = [row["id"] for row in rows]
    return [row for row in rows if ids.count(row["id"]) == 1]


def migrate(settings: dict) -> dict:
    """Upgrade only valid built-in connections. Never copy MCP secrets or commands."""
    servers = parse_mcp_servers(settings.get("mcp_servers"))
    legacy = [s for s in servers if s.get("auth") in ("apple", "microsoft")]
    if not legacy:
        return settings
    accounts = []
    for s in legacy:
        key = s.get("microsoft_service")
        account = s.get("microsoft_account")
        if (
            s.get("enabled", True) is not True
            or sum(x.get("id") == s.get("id") for x in servers) != 1
        ):
            continue
        if (
            s.get("auth") == "apple"
            and s.get("transport") == "apple_mail"
            and s.get("enabled") is True
        ):
            row = {"id": s.get("id"), "provider": "apple", "name": "Apple Mail"}
        elif (
            s.get("auth") == "microsoft"
            and s.get("transport") == "microsoft_graph"
            and s.get("url") == GRAPH
            and isinstance(key, str)
            and key in SERVICES
            and isinstance(account, str)
            and account
        ):
            [row] = microsoft_services(account, {key: s.get("microsoft_extended") is True})
        else:
            continue
        if configured(row) and row["id"] == s.get("id"):
            accounts.append(row)
    return {
        **settings,
        "mcp_servers": json.dumps([s for s in servers if s not in legacy]),
        SETTING: settings.get(SETTING, json.dumps(accounts)),
    }
