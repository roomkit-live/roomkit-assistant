"""Select roomkit-tools account sessions for a single desktop conversation."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from roomkit_tools import ToolError

from roomkit_assistant import account_config, apple_mail
from roomkit_assistant.account_review import Approval, suspicious_content
from roomkit_assistant.microsoft_account import MicrosoftError
from roomkit_assistant.microsoft_graph import GraphHost


class AccountTools:
    def __init__(self, ask: Callable[[Approval], None] | None) -> None:
        self._ask = ask
        self._hosts: list[GraphHost] = []
        self._tools: dict[str, Any] = {}
        self.grants: dict[str, str] = {}
        self._mail_calls: set[asyncio.Task] = set()
        self._closed = False

    def install(self, settings: dict, notice: Callable[[str], None]) -> list[dict]:
        configs = account_config.enabled(settings.get(account_config.SETTING))
        if not apple_mail.available():
            configs = [cfg for cfg in configs if cfg["provider"] != "apple"]
        if not configs:
            return []
        try:
            from roomkit_tools import AppleMail, AppleMailTool, MicrosoftGraphTool
        except ImportError:
            notice("Apple Mail and Microsoft require a newer version of roomkit-tools.")
            return []
        declared = []
        for cfg in configs:
            if cfg["provider"] == "apple":
                session: Any = AppleMail()
                adapter: Any = AppleMailTool
            else:
                host = GraphHost(cfg, self._ask)
                try:
                    session = host.session()
                except MicrosoftError as exc:
                    notice(str(exc))
                    continue
                self._hosts.append(host)
                adapter = MicrosoftGraphTool
            grant = f"account:{cfg['id']}"
            for contract in session.definitions():
                name = contract["name"]
                if name in self._tools:
                    continue
                definition = adapter(session, name).definition
                self._tools[name] = session
                self.grants[name] = grant
                declared.append({"type": "function", **definition})
        return declared

    def close(self) -> None:
        self._closed = True
        for host in self._hosts:
            host.close()
        for task in self._mail_calls:
            task.cancel()
        self._tools.clear()
        self.grants.clear()

    async def call(self, name: str, arguments: dict) -> str:
        from roomkit import ToolFailedError

        session = self._tools.get(name)
        if self._closed or session is None:
            raise ToolFailedError("This account tool is not enabled.")
        if suspicious_content(json.dumps(arguments, ensure_ascii=False)):
            raise ToolFailedError("Blocked a possible instruction injection in account data.")
        try:
            # Screen the envelope before releasing any structured content to the channel.
            if name.startswith("apple_mail_"):
                task = asyncio.create_task(session.call(name, arguments))
                self._mail_calls.add(task)
                try:
                    result = await task
                finally:
                    self._mail_calls.discard(task)
            else:
                if session.changes_state(name) and not self._ask:
                    raise ToolFailedError("Microsoft changes require approval in RoomKit.")
                result = await session.call(name, arguments)
        except (ToolError, MicrosoftError) as exc:
            raise ToolFailedError(str(exc)) from None
        except ToolFailedError:
            raise
        except Exception:
            raise ToolFailedError("Account request failed. Check access in Accounts.") from None
        if self._closed:
            raise ToolFailedError("This conversation has ended.")
        text: str = result["text"]
        if suspicious_content(text):
            raise ToolFailedError("Blocked a possible instruction injection in account data.")
        return text
