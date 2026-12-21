"""Built-in service instances owned by one conversation.

A fresh group replaces the whole previous group on stop. Card callbacks check
that their group is still current, including after an asynchronous lookup.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from roomkit_assistant import network_tools, route_tools, weather_tools
from roomkit_assistant.account_tools import AccountTools
from roomkit_assistant.agenda_tools import SETTINGS as AGENDA_SETTINGS
from roomkit_assistant.agenda_tools import AgendaService
from roomkit_assistant.cards.follow_up.model import FollowUpCard
from roomkit_assistant.checklist_tools import ChecklistTools
from roomkit_assistant.clock_tools import ClockTools
from roomkit_assistant.file_tools import FILE_TOOL_NAMES, FileTools
from roomkit_assistant.home_tools import NAMES as HOME_TOOLS
from roomkit_assistant.home_tools import HomeService
from roomkit_assistant.interactive_views import InteractiveViews
from roomkit_assistant.recipe_tools import RecipeTools
from roomkit_assistant.skill_tasks.model import TaskReview
from roomkit_assistant.web_tools import WEB_TOOL_NAMES, WebTools

logger = logging.getLogger(__name__)


class Lookup(Protocol):
    def definition(self, *, cards: bool) -> dict: ...
    async def call(self, name: str, arguments: dict) -> str: ...


class LookupFactory(Protocol):
    def create(self, settings: dict, display: Callable[[Any], None]) -> Lookup | None: ...


# A single declaration associates each name with its builder and handler.
_LOOKUPS: dict[str, LookupFactory] = {
    route_tools.NAME: route_tools.RouteTools,
    weather_tools.NAME: weather_tools.WeatherTools,
}


@dataclass
class SessionTools:
    accounts: AccountTools | None = None
    watch_review: FollowUpCard | None = None
    task_review: TaskReview | None = None
    search_reports: dict[str, str] = field(default_factory=dict)
    files: FileTools | None = None
    web: WebTools | None = None
    network: dict[str, Any] = field(default_factory=dict)
    checklist: ChecklistTools | None = None
    recipe: RecipeTools | None = None
    views: InteractiveViews | None = None
    home: HomeService | None = None
    agenda: dict[str, AgendaService] = field(default_factory=dict)
    clocks: ClockTools | None = None
    lookups: dict[str, Lookup] = field(default_factory=dict)

    def install_lookups(
        self,
        settings: dict,
        off: frozenset[str],
        display: Callable[[Any], None],
        notice: Callable[[str], None],
    ) -> list[dict]:
        definitions = []
        for name, factory in _LOOKUPS.items():
            if name in off:
                continue
            try:
                lookup = factory.create(settings, display)
            except ValueError as exc:
                notice(str(exc))
                continue
            if lookup is not None:
                self.lookups[name] = lookup
                definitions.append(lookup.definition(cards="show_card" not in off))
        return definitions

    def install_network(
        self, settings: dict, off: frozenset[str], notice: Callable[[str], None]
    ) -> list[dict]:
        if settings.get(network_tools.SETTING) is not True:
            return []
        try:
            adapters = network_tools.adapters(off)
            definitions = [{"type": "function", **tool.definition} for tool in adapters.values()]
        except Exception:
            logger.exception("Network tools not declared")
            notice("Local network tools are unavailable.")
            return []
        self.network = adapters
        return definitions

    async def call_private(
        self,
        name: str,
        arguments: dict[str, Any],
        allowed: Callable[[str], bool],
        display: Callable[[Any], None],
    ) -> str | None:
        """Return None only for names outside these private services."""
        if name in AGENDA_SETTINGS or name in HOME_TOOLS:
            source = self.home if name in HOME_TOOLS else self.agenda.get(name)
            if source is None or not allowed(name):
                return '{"error":"Source unavailable in this conversation"}'
            text, snapshot = await source.call(name, arguments)
            current = self.home if name in HOME_TOOLS else self.agenda.get(name)
            if current is not source or not allowed(name):
                return '{"error":"Private source access ended"}'
            if snapshot is not None:
                display(snapshot)
            return text

        service: Lookup | ChecklistTools | RecipeTools | None
        if name in _LOOKUPS:
            service = self.lookups.get(name)
        elif name == "manage_recipe":
            service = self.recipe
        elif name == "manage_checklist":
            service = self.checklist
        else:
            return None
        if service is None or not allowed(name):
            return '{"error":"Tool unavailable in this conversation"}'
        result = await service.call(name, arguments)
        if not allowed(name):
            return '{"error":"Private source access ended"}'
        return result

    async def install_files_and_web(
        self, settings: dict, off: frozenset[str], notice: Callable[[str], None], *, cards: bool
    ) -> list[dict]:
        """The file tools on the chosen folders and the web tools, those the
        user left on.  A search that cannot run (no key) is left out and the
        chat says why; the page reader stays."""
        wanted = frozenset(FILE_TOOL_NAMES + WEB_TOOL_NAMES) - off
        declared: list[dict] = []
        try:
            self.files = await FileTools.create(settings, wanted)
        except Exception:
            logger.exception("File tools not declared")
            self.files = None
        if self.files is not None:
            declared += self.files.definitions
        try:
            self.web, missing = WebTools.create(settings, wanted)
        except Exception:
            logger.exception("Web tools not declared")
            self.web, missing = None, ""
        if missing:
            notice(f"The assistant cannot search the web: {missing}")
        if self.web is not None:
            declared += self.web.session_definitions(cards=cards)
        return declared
