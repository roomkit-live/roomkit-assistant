"""The web (roomkit-tools): search it and read a page.

``web_search`` runs on the service Settings → Tools & Skills → Built-in tools chooses:
Exa's hosted search without an account (roomkit-tools' default), or OpenAI's
web search with the OpenAI key of Settings → Providers and a model that
supports it. ``web_fetch`` reads a public HTTP(S) page; roomkit-tools refuses
local and private addresses and marks what a page says as untrusted data.

Neither is a session tool: a background task the assistant starts gets them
too, to look things up while the conversation goes on.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

PROVIDER_SETTING = "web_search_provider"
MODEL_SETTING = "web_search_openai_model"

# The search services, as the Tools tab offers them.
SEARCH_PROVIDERS: tuple[tuple[str, str], ...] = (
    ("exa", "Exa, no account"),
    ("openai", "OpenAI, with your OpenAI key"),
)

# Every web tool, in the order the model reads them.
WEB_TOOL_NAMES = ("web_search", "web_fetch")


class SearchUnavailableError(Exception):
    """The chosen search service cannot run: the message says why."""


def search_model(settings: dict[str, Any]) -> str:
    """The OpenAI model the search runs on: the Tools tab's, else the
    conversation's OpenAI model."""
    return str(settings.get(MODEL_SETTING) or settings.get("vc_openai_model") or "").strip()


def search_unavailable(settings: dict[str, Any]) -> str:
    """Check the required fields without creating a client or sending a query."""
    if settings.get(PROVIDER_SETTING) == "openai":
        if not str(settings.get("openai_api_key") or "").strip():
            return "OpenAI web search needs an OpenAI key (Settings → Providers)."
        if not search_model(settings):
            return "OpenAI web search needs a model (Tools & Skills → Built-in tools)."
    return ""


def search_backend(settings: dict[str, Any]) -> Any:
    """The roomkit-tools search backend the settings choose."""
    from roomkit_tools.search import ExaSearch, OpenAISearch

    if reason := search_unavailable(settings):
        raise SearchUnavailableError(reason)
    if settings.get(PROVIDER_SETTING) == "openai":
        key = str(settings.get("openai_api_key") or "").strip()
        return OpenAISearch(api_key=key, model=search_model(settings))
    return ExaSearch()


class WebTools:
    """One session's web tools: their declarations and their calls."""

    def __init__(self, adapters: dict[str, Any]) -> None:
        self._adapters = adapters

    @classmethod
    def create(
        cls, settings: dict[str, Any], wanted: frozenset[str]
    ) -> tuple[WebTools | None, str]:
        """The web tools in *wanted* (None when none is built), and why the
        search is missing when it is wanted and its service cannot run."""
        from roomkit_tools import WebFetchTool, WebSearchTool
        from roomkit_tools.roomkit import WebFetch, WebSearch

        adapters: dict[str, Any] = {}
        missing = ""
        if "web_search" in wanted:
            try:
                adapters["web_search"] = WebSearch(WebSearchTool(backend=search_backend(settings)))
            except SearchUnavailableError as exc:
                missing = str(exc)
        if "web_fetch" in wanted:
            adapters["web_fetch"] = WebFetch(WebFetchTool())
        return (cls(adapters) if adapters else None), missing

    @property
    def definitions(self) -> list[dict[str, Any]]:
        return [{"type": "function", **adapter.definition} for adapter in self._adapters.values()]

    def session_definitions(self, *, cards: bool) -> list[dict[str, Any]]:
        definitions = self.definitions
        if cards:
            for tool in definitions:
                if tool["name"] == "web_search":
                    tool["description"] += (
                        " Sources appear automatically. For recommendations, use show_card"
                        " with type search once for the final picks in the user's language."
                    )
        return definitions

    def serves(self, name: str) -> bool:
        return name in self._adapters

    async def call(self, name: str, arguments: dict[str, Any]) -> str | list[Any]:
        output: str | list[Any] = await self._adapters[name].handler(name, arguments)
        return output

    async def search_with_sources(
        self, arguments: dict[str, Any]
    ) -> tuple[str | list[Any], object]:
        """Read the adapter's structured result without changing the model's reply."""
        from roomkit.tools.context import ToolCallContext, current_tool_call, tool_turn_context

        call = current_tool_call()
        if call is None:
            call = ToolCallContext()
            with tool_turn_context(call=call):
                output = await self.call("web_search", arguments)
        else:
            output = await self.call("web_search", arguments)
        return output, (call.structured_content or {}).get("data")
