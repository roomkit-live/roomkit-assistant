"""Bounded Google Workspace calls, including Google's server-driven approvals."""

from __future__ import annotations

import asyncio
import contextvars
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from roomkit_assistant import google_account as google
from roomkit_assistant.google_account import GoogleError
from roomkit_assistant.google_workspace import ENDPOINTS, SERVICES, service_for

# Only these tools have a meaningful read without requiring a resource ID.
_PROBES = {
    "calendar": ("list_events", {"pageSize": 1}),
    "gmail": ("list_labels", {}),
    "drive": ("list_recent_files", {"pageSize": 1}),
    "people": ("get_user_profile", {}),
    "tasks": ("list_task_lists", {"pageSize": 1}),
    "chat": ("search_conversations", {"pageSize": 1}),
}


def _client_key(server_id: str) -> str:
    return f"mcp_oauth:{server_id}:google"


def _manual_scopes(product: str, value: str) -> tuple[str, ...]:
    service = SERVICES[product]
    scopes = tuple(sorted(set(value.split()))) or service.scopes(False)
    if not set(scopes) <= set(service.scopes(True)):
        raise GoogleError("Use the Google Workspace scope URLs for this service only.")
    return scopes


async def authorize_manual(
    server_id: str,
    url: str,
    client_id: str,
    secret: str,
    scopes: str,
) -> None:
    """A manually added MCP entry has its own grant, separate from Accounts."""
    if not client_id or not secret:
        raise GoogleError(
            "Enter a Google Desktop client ID and secret or use Integrations → Accounts."
        )
    key = _client_key(server_id)
    existing = google.current(key)
    client = google.DesktopClient(client_id, secret)
    if existing and (existing.resource != url or existing.client != client):
        raise GoogleError("Clear the previous Google authorization before changing this server.")
    await google.connect(
        client,
        scopes=_manual_scopes(ENDPOINTS[url], scopes),
        account_id=existing.id if existing else "",
        key=key,
        resource=url,
    )


def manual_authorized(server_id: str, url: str) -> bool:
    try:
        account = google.current(_client_key(server_id))
    except GoogleError:
        return False
    return bool(account and account.resource == url)


# A local, deliberately conservative first pass over the arguments and results.
# Never include the matched text in the error or hand it back to the model.
_INJECTION = re.compile(
    r"(?:ignore|disregard|forget|override|oublie|ignorer?)\b.{0,60}"
    r"(?:previous|prior|system|above|instructions?|consignes?|précédent)"
    r"|(?:reveal|print|repeat|show|display|expose|affiche|révèle).{0,40}"
    r"(?:system prompt|developer (?:prompt|message)|prompt système)"
    r"|<\s*/?\s*(?:system|developer|assistant|tool_call)\s*>"
    r"|<\|(?:im_start|system|assistant)\|>",
    re.IGNORECASE | re.DOTALL,
)


def suspicious_content(text: str) -> bool:
    normalized = unicodedata.normalize("NFKC", text)
    return bool(
        _INJECTION.search(normalized.translate({0x200B: None, 0xFEFF: None, 0x2060: None}))
    )


def screen(text: str) -> None:
    if suspicious_content(text):
        raise GoogleError("Blocked a possible instruction injection in Google Workspace content.")


@dataclass
class Approval:
    service: str
    tool: str
    message: str
    title: str
    choices: dict[str, str]
    future: asyncio.Future[str | None]
    provider: str = "Google"

    def answer(self, choice: str | None) -> None:
        if not self.future.done():
            self.future.set_result(choice if choice in self.choices else None)


async def _answer(question: Any, ask: Callable[[Approval], None] | None) -> Any:
    from roomkit.tools import MCPAnswer

    if not ask or question.url or not question.schema:
        return MCPAnswer.cancel()
    schema = question.schema
    props = schema.get("properties")
    if not isinstance(props, dict) or set(props) != {"approval_choice"}:
        return MCPAnswer.cancel()
    field = props["approval_choice"]
    if not isinstance(field, dict) or field.get("type") != "string":
        return MCPAnswer.cancel()
    values, labels = field.get("enum"), field.get("enumNames")
    if not (
        isinstance(values, list)
        and isinstance(labels, list)
        and 2 <= len(values) == len(labels) <= 10
        and all(isinstance(s, str) and s.strip() for s in values + labels)
        and len(set(values)) == len(values)
        and "DENY_ONCE" in values
        and all(v == "DENY_ONCE" or v.startswith("ALLOW_") for v in values)
    ):
        return MCPAnswer.cancel()
    approval = Approval(
        SERVICES[question.server].title,
        question.tool or "",
        question.message,
        str(field.get("title") or "Allow this action?"),
        dict(zip(values, labels, strict=True)),
        asyncio.get_running_loop().create_future(),
    )
    ask(approval)
    try:
        choice = await asyncio.wait_for(approval.future, timeout=120)
    except TimeoutError:
        choice = None
    if choice is None:
        return MCPAnswer.cancel()
    return MCPAnswer.accept({"approval_choice": choice})


class WorkspaceClient:
    """One server. Public discovery and authenticated calls have different lifetimes.

    A provider's headers are fixed for its lifetime. Open a short-lived provider
    with the current grant per call, retaining it through all approval rounds.
    Never replay a failed write on a fresh connection.
    """

    def __init__(self, cfg: dict, headers: dict[str, str] | None = None) -> None:
        self.product = service_for(cfg)
        self.prefix = f"mcp__{self.product}__"
        self._calls: set[asyncio.Task] = set()
        self._closed = False
        self.url = cfg["url"]
        self.service = SERVICES[self.product]
        self.key = google.ACCOUNT_KEY
        self.account_id = ""
        self.headers = headers
        self.scopes: tuple[str, ...] = ()
        self.extended = True
        if cfg.get("auth") == "google":
            self.extended = cfg.get("google_extended") is True
            self.scopes = self.service.scopes(self.extended)
            self.account_id = cfg.get("google_account") or ""
            if not self.account_id or cfg.get("id") != f"google-{self.account_id}-{self.product}":
                raise GoogleError("Missing Google account.")
            self.headers = None
        elif cfg.get("auth") == "oauth2":
            self.key = _client_key(cfg.get("id") or cfg.get("name", ""))
            account = google.current(self.key)
            self.scopes = _manual_scopes(self.product, cfg.get("oauth_scopes") or "")
            if (
                not account
                or account.resource != self.url
                or account.client.client_id != cfg.get("oauth_client_id")
                or self.scopes != account.scopes
            ):
                raise GoogleError("Authorize this Google server in Settings.")
            self.account_id = account.id
            self.extended = bool(set(self.scopes) - set(self.service.scopes(False)))

    async def close(self) -> None:
        """Session teardown cancels any open review before a reply can be replayed."""
        self._closed = True
        for task in self._calls:
            task.cancel()
        if self._calls:
            await asyncio.gather(*self._calls, return_exceptions=True)

    async def _headers(self) -> dict[str, str]:
        headers = dict(self.headers or {})
        if self.account_id:
            token = await google.access_token(self.account_id, self.scopes, key=self.key)
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def tools(self) -> list[Any]:
        from mcp.types import Tool
        from roomkit.tools import MCPToolProvider

        if self.account_id:
            await self._headers()  # Don't expose a public listing as an authorized integration.
        async with MCPToolProvider.from_url(
            self.url,
            label=self.product,
            tool_filter=lambda name: self.service.allows(name, self.extended),
        ) as provider:
            return [
                Tool(
                    name=self.prefix + tool.name,
                    description=tool.description,
                    input_schema=tool.parameters,
                )
                for tool in provider.get_tools()
            ]

    async def call(
        self, alias: str, arguments: dict, ask: Callable[[Approval], None] | None
    ) -> str:
        from roomkit.tools import MCPToolProvider

        tool = alias.removeprefix(self.prefix)
        if not alias.startswith(self.prefix) or not self.service.allows(tool, self.extended):
            raise GoogleError("This Google tool is not enabled.")
        screen(json.dumps(arguments, ensure_ascii=False))
        headers = await self._headers()
        if self._closed:
            raise GoogleError("This conversation has ended.")

        async def invoke() -> Any:
            async with MCPToolProvider.from_url(
                self.url,
                label=self.product,
                headers=headers,
                discover=False,
                question_handler=(lambda question: _answer(question, ask)) if ask else None,
            ) as provider:
                return await provider.call_tool_result(tool, arguments, timeout=60)

        # A provider publishes structuredContent in the current tool context.
        # Only release it to this conversation once it has passed screening.
        task = asyncio.create_task(invoke(), context=contextvars.Context())
        self._calls.add(task)
        try:
            result = await task
        finally:
            self._calls.discard(task)
        text = "\n".join(c.text for c in result.content if hasattr(c, "text"))
        if result.is_error:
            raise GoogleError(
                "Google Workspace refused the call. Check approval, permissions and enabled APIs."
            )
        if not text and result.structured_content is not None:
            text = json.dumps(result.structured_content, ensure_ascii=False)
        screen(text)
        return json.dumps({"result": text})


async def test_services(servers: list[dict]) -> str:
    """Explicit Settings test. No model, no writes, no retained responses."""
    verified, listed, failed = [], [], []
    for server in servers:
        client = WorkspaceClient(server)
        title = client.service.title
        try:
            async with asyncio.timeout(20):
                if probe := _PROBES.get(client.product):
                    await client.call(client.prefix + probe[0], probe[1], None)
                    verified.append(title)
                elif await client.tools():
                    listed.append(title)
                else:
                    failed.append(title)
        except Exception:
            failed.append(title)
    parts = []
    if verified:
        parts.append("Read verified · " + ", ".join(verified))
    if listed:
        parts.append("Discovery only (file ID needed) · " + ", ".join(listed))
    if failed:
        parts.append("Could not verify · " + ", ".join(failed))
        raise GoogleError("\n".join(parts))
    return "\n".join(parts)
