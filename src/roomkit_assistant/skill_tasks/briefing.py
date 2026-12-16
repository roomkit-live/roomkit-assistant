"""Assemble approved sections locally. The web reader receives public news criteria only."""

from __future__ import annotations

import asyncio

from pydantic import Field, model_validator

from roomkit_assistant import agenda_tools
from roomkit_assistant.cards.schema import OptionalDetail, OptionalLabel
from roomkit_assistant.cleanup import app_sockets
from roomkit_assistant.skill_tasks import news, web
from roomkit_assistant.skill_tasks.search import Brief, Preview
from roomkit_assistant.skill_tasks.sources import Scan, Source
from roomkit_assistant.weather_tools import weather_backend
from roomkit_assistant.web_tools import WEB_TOOL_NAMES


class Criteria(news.Criteria):
    skill = "morning-briefing"
    needs_sites = False
    query: OptionalDetail = Field(
        default="", description="Public query. Omit for a briefing without news."
    )
    weather_location: OptionalLabel = Field(default="", description="City for the daily forecast.")
    include_agenda: bool = Field(
        default=False, description="Include today's calendar only if requested."
    )

    @model_validator(mode="after")
    def sections(self) -> Criteria:
        if bool(self.query) != bool(self.sites):
            raise ValueError("For news supply both query and sites, otherwise omit both")
        if not self.tools:
            raise ValueError("Choose weather_location, include_agenda or a news query and sites")
        return self

    @property
    def tools(self) -> tuple[str, ...]:
        tools = list(WEB_TOOL_NAMES) if self.query else []
        if self.weather_location:
            tools.append("get_weather")
        if self.include_agenda:
            tools.append("get_agenda")
        return tuple(tools)

    @property
    def preview(self) -> Preview:
        parts = []
        if self.include_agenda:
            parts.append("Calendar")
        if self.weather_location:
            parts.append(f"Weather in {self.weather_location}")
        if self.query:
            parts.append("News")
        label = " · ".join(parts)
        return Preview(
            "Briefing",
            label,
            self.query,
            label,
            f"News up to {self.max_age_days} days old" if self.query else "Daily summary",
        )

    def page_request(self) -> str:
        raise ValueError("Only the public news section can be sent to the page reader")

    @property
    def plan(self) -> str:
        return super().plan if self.query else "No web search"


async def _agenda(settings: dict, day: str) -> str:
    from roomkit_tools import AgendaTool

    source = agenda_tools.providers("get_agenda")[settings["calendar_provider"]]
    data = (await AgendaTool(backend=source.build()).get_agenda(day))["data"]
    if data["date"] != day:
        raise ValueError("Wrong calendar day")
    events = data["events"]
    if not events:
        return "Calendar · No events"
    lines = []
    for event in events[:5]:
        start = event["start"]
        when = "All day" if len(start) == 10 else "Ongoing" if start[:10] < day else start[11:16]
        title = " ".join(event["title"].split())[:96]
        lines.append(f"{when} · {title}")
    if data["truncated"] or len(events) > len(lines):
        lines.append("More events in Calendar")
    return "\n".join(lines)


async def _forecast(settings: dict, city: str, day: str) -> str:
    from roomkit_tools import WeatherTool

    async with app_sockets():
        service = WeatherTool(backend=weather_backend(settings))
        data = (await service.get_weather(city))["data"]
    today = next(item for item in data["daily"] if item["day"] == day)
    low, high = today["temperature_min_c"], today["temperature_max_c"]
    condition = today["condition"].replace("_", " ")
    return f"{data['location']} · {condition} · {low:g}–{high:g} °C"


async def prepare(rule: Criteria, settings: dict) -> Scan:
    day = rule.today.isoformat()
    result = Scan()
    agenda = forecast = ""
    if rule.include_agenda:
        try:
            agenda = await _agenda(settings, day)
            result.sources.append(Source(site="Calendar", status="available"))
        except Exception:
            result.sources.append(Source(site="Calendar", status="unavailable"))
    if rule.weather_location:
        try:
            async with asyncio.timeout(20):
                forecast = await _forecast(settings, rule.weather_location, day)
            result.sources.append(Source(site="Weather", status="available"))
        except Exception:
            result.sources.append(Source(site="Weather", status="unavailable"))
    if rule.query:
        public = news.Criteria(query=rule.query, sites=rule.sites, max_age_days=rule.max_age_days)
        public.on_day(rule.today)
        try:
            async with asyncio.timeout(115):
                articles = await web.scan(public, settings)
            result.matches.extend(articles.matches)
            result.sources.extend(articles.sources)
        except Exception:
            result.sources.append(Source(site="News", status="search failed"))
    if not result.failed:
        result.briefing = Brief(
            day=rule.today,
            required=rule.tools,
            agenda=agenda,
            forecast=forecast,
            news=bool(rule.query),
            gaps=bool(result.failures),
        )
    return result
