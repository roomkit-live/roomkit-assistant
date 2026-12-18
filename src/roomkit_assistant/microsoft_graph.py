"""Expose selected Microsoft Graph operations through RoomKit's agent tool registry."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from roomkit_assistant import microsoft_account as microsoft
from roomkit_assistant.microsoft_account import MicrosoftError
from roomkit_assistant.microsoft_operations import SERVICES, read_request, write_request
from roomkit_assistant.workspace_client import Approval, suspicious_content

PREFIX = "mcp__microsoft_"


def requested_scopes(selection: dict[str, bool]) -> tuple[str, ...]:
    return tuple(
        sorted({s for key, write in selection.items() for s in SERVICES[key].scopes(write)})
    )


def servers(account_id: str, selection: dict[str, bool]) -> list[dict]:
    # Per-service IDs bind each agent permission to this connection.
    return [
        {
            "id": f"microsoft-{account_id}-{key}",
            "name": f"Microsoft · {SERVICES[key].title}",
            "transport": "microsoft_graph",
            "auth": "microsoft",
            "url": microsoft.GRAPH,
            "microsoft_account": account_id,
            "microsoft_service": key,
            "microsoft_extended": extended,
            "instructions": False,
            "skills": False,
        }
        for key, extended in selection.items()
    ]


def _checked(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False)
    if suspicious_content(text):
        raise MicrosoftError("Blocked a possible instruction injection in Microsoft content.")
    if len(text) > 64000:
        raise MicrosoftError("Microsoft result too large. Narrow your request.")
    return text


class GraphClient:
    def __init__(self, cfg: dict) -> None:
        key = str(cfg.get("microsoft_service", ""))
        account_id = cfg.get("microsoft_account")
        if (
            key not in SERVICES
            or not isinstance(account_id, str)
            or not account_id
            or cfg.get("id") != f"microsoft-{account_id}-{key}"
            or cfg.get("transport") != "microsoft_graph"
            or cfg.get("auth") != "microsoft"
            or cfg.get("url") != microsoft.GRAPH
        ):
            raise MicrosoftError("Reconnect Microsoft in Settings → Integrations → Accounts.")
        self.account_id = account_id
        self.service = SERVICES[key]
        write = cfg.get("microsoft_extended") is True
        self.scopes = self.service.scopes(write)
        enabled = self.service.readers + ((self.service.writer,) if write else ())
        self.operations = {f"{PREFIX}{key}__{op.name}": op for op in enabled}
        self._reviews: set[asyncio.Future[str | None]] = set()
        self._closed = False

    async def close(self) -> None:
        self._closed = True
        for pending in self._reviews:
            if not pending.done():
                pending.set_result(None)

    async def tools(self) -> list[Any]:
        from mcp.types import Tool

        microsoft.require(self.account_id, self.scopes)
        return [
            Tool(
                name=alias,
                description=f"{self.service.title} · {op.description}",
                input_schema=op.schema(),
            )
            for alias, op in self.operations.items()
        ]

    async def _approve(self, args: dict, ask: Callable[[Approval], None] | None) -> None:
        if not ask:
            raise MicrosoftError("Microsoft changes require approval in RoomKit.")
        account = microsoft.require(self.account_id, self.scopes)
        request = Approval(
            self.service.title,
            self.service.writer.name,
            f"Account · {account.label}\n\n" + json.dumps(args, ensure_ascii=False, indent=2),
            "Allow this action once?",
            {"DENY_ONCE": "Cancel", "ALLOW_ONCE": "Allow once"},
            asyncio.get_running_loop().create_future(),
            provider="Microsoft",
        )
        self._reviews.add(request.future)
        try:
            ask(request)
            allowed = await asyncio.wait_for(request.future, timeout=120)
        except TimeoutError:
            allowed = None
        finally:
            self._reviews.discard(request.future)
        if allowed != "ALLOW_ONCE":
            raise MicrosoftError("The Microsoft action was not approved.")

    async def _token(self) -> str:
        token = await microsoft.access_token(self.account_id, self.scopes)
        if self._closed:
            raise MicrosoftError("This conversation has ended.")
        return token

    async def call(
        self, alias: str, arguments: dict, ask: Callable[[Approval], None] | None
    ) -> str:
        operation = self.operations.get(alias)
        if not operation or self._closed:
            raise MicrosoftError("This Microsoft tool is not enabled.")
        args = dict(arguments)
        operation.validate(args)
        _checked(args)
        if operation == self.service.writer:
            path, body = write_request(operation.name, args)
            await self._approve(args, ask)
            # Re-check local permissions after the dialog. Never replay a write.
            result = await microsoft.graph(await self._token(), path, body=body)
            return _checked(
                {
                    "result": "Accepted" if path == "/sendMail" else "Created",
                    "id": result.get("id"),
                }
            )
        path, params = read_request(operation.name, args)
        result = await microsoft.graph(await self._token(), path, params=params)
        microsoft.require(self.account_id, self.scopes)
        # Drop Graph metadata, pagination URLs and pre-authenticated download links.
        fields = params["$select"].split(",")
        items = result.get("value", []) if "$top" in params else [result]
        rows = [{k: item[k] for k in fields if k in item} for item in items[:20]]
        return _checked({"result": rows, "more_available": bool(result.get("@odata.nextLink"))})

    async def probe(self) -> None:
        path, params = read_request(self.service.readers[0].name, {}, probe=True)
        result = await microsoft.graph(await self._token(), path, params=params)
        if not isinstance(result.get("value"), list):
            raise MicrosoftError("Unexpected Microsoft service response.")


async def test_services(servers: list[dict]) -> str:
    """Probe only the selected services. Never publish the sample to an agent."""

    async def check(cfg: dict) -> tuple[str, bool]:
        client = GraphClient(cfg)
        try:
            async with asyncio.timeout(25):
                await client.probe()
        except (TimeoutError, MicrosoftError):
            return client.service.title, False
        return client.service.title, True

    checks = await asyncio.gather(*(check(s) for s in servers))
    passed = [title for title, ok in checks if ok]
    failed = [title for title, ok in checks if not ok]
    message = "Read verified · " + ", ".join(passed) if passed else ""
    if failed:
        raise MicrosoftError((message + "\nCould not verify · " + ", ".join(failed)).strip())
    return message
