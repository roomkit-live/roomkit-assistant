"""Credential and consent callbacks for roomkit-tools MicrosoftGraph sessions."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from roomkit_tools import ToolError

from roomkit_assistant import microsoft_account as microsoft
from roomkit_assistant.account_config import SERVICES, configured
from roomkit_assistant.account_review import Approval, suspicious_content
from roomkit_assistant.microsoft_account import MicrosoftError


def requested_scopes(selection: dict[str, bool]) -> tuple[str, ...]:
    return tuple(
        sorted({s for key, write in selection.items() for s in SERVICES[key].scopes(write)})
    )


class GraphHost:
    def __init__(self, cfg: dict, ask: Callable[[Approval], None] | None) -> None:
        if cfg.get("provider") != "microsoft" or not configured(cfg):
            raise MicrosoftError("Reconnect Microsoft in Settings → Integrations → Accounts.")
        self.account_id = cfg["account_id"]
        self.key = cfg["service"]
        self.service = SERVICES[self.key]
        self.write = cfg["write"]
        self.scopes = self.service.scopes(self.write)
        self.ask = ask
        self._reviews: set[asyncio.Future[str | None]] = set()
        self._closed = False

    def session(self) -> Any:
        try:
            from roomkit_tools import MicrosoftGraph
        except ImportError:
            raise MicrosoftError("Microsoft requires a newer version of roomkit-tools.") from None
        microsoft.require(self.account_id, self.scopes)
        return MicrosoftGraph(self.key, self.write, self)

    def close(self) -> None:
        self._closed = True
        for pending in self._reviews:
            if not pending.done():
                pending.set_result(None)

    async def request(self, request: dict) -> dict:
        token = await microsoft.access_token(self.account_id, self.scopes)
        if self._closed:
            raise MicrosoftError("This conversation has ended.")
        response = await microsoft.graph(token, **request)
        microsoft.require(self.account_id, self.scopes)
        return response

    async def approve(self, review: dict) -> bool:
        if not self.ask or self._closed:
            return False
        name = review["operation"]
        deleting = review["method"] == "DELETE"
        details = json.dumps(review["arguments"], ensure_ascii=False, indent=2)
        if title := review["current_name"]:
            if suspicious_content(title):
                raise MicrosoftError(
                    "Blocked a possible instruction injection in Microsoft content."
                )
            details = f"Current name · {json.dumps(title, ensure_ascii=False)}\n\n{details}"
        question = "Allow this action once?"
        if deleting:
            question = (
                "Delete this list and all of its tasks?"
                if name == "delete_task_list"
                else "Delete this task?"
            )
        account = microsoft.require(self.account_id, self.scopes)
        request = Approval(
            self.service.title,
            name,
            f"Account · {account.label}\n\n{details}",
            question,
            {"DENY_ONCE": "Cancel", "ALLOW_ONCE": "Delete" if deleting else "Allow once"},
            asyncio.get_running_loop().create_future(),
            provider="Microsoft",
        )
        self._reviews.add(request.future)
        try:
            self.ask(request)
            return await asyncio.wait_for(request.future, timeout=120) == "ALLOW_ONCE"
        except TimeoutError:
            return False
        finally:
            self._reviews.discard(request.future)


async def test_services(services: list[dict]) -> str:
    """Probe only the selected services. Never publish the sample to an agent."""

    import roomkit_tools

    if not hasattr(roomkit_tools, "MicrosoftGraph"):
        raise MicrosoftError("Microsoft requires a newer version of roomkit-tools.")

    async def check(cfg: dict) -> tuple[str, bool]:
        client = GraphHost(cfg, None)
        try:
            async with asyncio.timeout(25):
                await client.session().probe()
        except (TimeoutError, MicrosoftError, ToolError):
            return client.service.title, False
        return client.service.title, True

    checks = await asyncio.gather(*(check(s) for s in services))
    passed = [title for title, ok in checks if ok]
    failed = [title for title, ok in checks if not ok]
    message = "Read verified · " + ", ".join(passed) if passed else ""
    if failed:
        raise MicrosoftError((message + "\nCould not verify · " + ", ".join(failed)).strip())
    return message
