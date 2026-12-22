"""Resolve callable names once, then recheck profile permissions before dispatch."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

from roomkit_assistant import desktop_profiles
from roomkit_assistant.account_review import Approval
from roomkit_assistant.agent_profiles import DENIED, AgentLibrary, AgentProfile, Decision, ToolRule
from roomkit_assistant.settings import load_setting
from roomkit_assistant.tool_catalog import APP_TOOL_NAMES, disabled_tools


class ToolAccess:
    def __init__(
        self,
        profile: AgentProfile,
        origins: dict[str, tuple[str, str]],
    ) -> None:
        self.profile = profile
        self.origins = origins
        self._saved = bool(load_setting("agent_profiles"))
        self._pending: set[asyncio.Future] = set()
        self._closed = False

    def _rule(self, profile: AgentProfile, name: str) -> ToolRule:
        if name == "coding_task_models":
            return ToolRule() if any(k.startswith("acp:") for k in profile.tools) else DENIED
        key, operation = self.origins.get(name, (name, ""))
        if key == "get_date_info":
            key = "get_current_date"
        if name not in self.origins and name not in APP_TOOL_NAMES:
            return DENIED
        if key not in profile.tools:
            return DENIED
        return profile.permissions.rule(key, operation)

    def offered(self, name: str, *, autonomous: bool) -> bool:
        rule = self._rule(self.profile, name)
        return (rule.autonomous if autonomous else rule.conversation) != "deny"

    def _decision(self, name: str, autonomous: bool) -> Decision:
        if self._closed:
            return "deny"
        key, _ = self.origins.get(name, (name, ""))
        off = disabled_tools({"disabled_tools": load_setting("disabled_tools")})
        if key in off or (name == "get_date_info" and "get_current_date" in off):
            return "deny"
        rules = [self._rule(self.profile, name)]
        # Never broaden a running session, including while an approval is on screen.
        raw = load_setting("agent_profiles")
        if raw or self._saved:
            try:
                current = AgentLibrary.read(raw).by_id()[self.profile.id]
            except (ValueError, KeyError):
                return "deny"
            if name in self.origins:
                setting = {
                    "account": "account_tools",
                    "mcp": "mcp_servers",
                    "cli": "cli_tools",
                }.get(key.partition(":")[0])
                if not setting or not any(
                    item.key == key
                    for item in desktop_profiles.integrations({setting: load_setting(setting)})
                ):
                    return "deny"
            rules.append(self._rule(current, name))
        modes = {rule.autonomous if autonomous else rule.conversation for rule in rules}
        if "deny" in modes:
            return "deny"
        return "ask" if "ask" in modes else "allow"

    async def authorize(
        self,
        name: str,
        arguments: dict,
        ask: Callable[[Approval], None],
        *,
        autonomous: bool,
    ) -> bool:
        decision = self._decision(name, autonomous)
        if decision != "ask":
            return decision == "allow"
        details = json.dumps(arguments, indent=2, ensure_ascii=False)
        future: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()
        request = Approval(
            service=self.profile.name,
            tool=name,
            message=details,
            title=f"Allow {self.profile.name} to run {name} once?",
            choices={"DENY_ONCE": "Deny", "ALLOW_ONCE": "Allow once"},
            future=future,
            provider="Agent task" if autonomous else "Agent",
            background=autonomous,
        )
        self._pending.add(future)
        try:
            ask(request)
            async with asyncio.timeout(300):
                choice = await future
        except TimeoutError:
            return False
        finally:
            self._pending.discard(future)
            request.answer(None)
        return (
            choice == "ALLOW_ONCE"
            and details == json.dumps(arguments, indent=2, ensure_ascii=False)
            and self._decision(name, autonomous) != "deny"
        )

    def close(self) -> None:
        self._closed = True
        for future in self._pending:
            if not future.done():
                future.set_result(None)
