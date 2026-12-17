"""Approved daily searches, saved evidence and private briefings with offline providers."""

import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from vc_harness import until

from roomkit_assistant import agenda_tools, notification_tool
from roomkit_assistant.cards.skill_task.view import explain
from roomkit_assistant.notifications import NotificationHistory
from roomkit_assistant.settings import save_settings
from roomkit_assistant.skill_tasks import briefing, news, tools, web
from roomkit_assistant.skill_tasks.dates import verified_date
from roomkit_assistant.skill_tasks.registry import SEARCHES
from roomkit_assistant.skill_tasks.service import SkillTasks, available, local_change
from roomkit_assistant.skill_tasks.sources import Scan
from roomkit_assistant.skill_tasks.store import TaskStore
from roomkit_assistant.widgets.skill_task_row import SkillTaskRow

TODAY = date(2026, 4, 19)
URL = "https://source.example/story"
SCHEDULE = {"timezone": "Pacific/Kiritimati", "cron": "15 7 * * *"}
ARTICLE = dict(
    headline="New park opens",
    published="2026-04-18",
    date_quote="18 April 2026",
    excerpt="The park is open every day.",
)
OFFER = dict(
    product="Alpha X1",
    currency="EUR",
    price=129.99,
    price_quote="129.99 EUR",
    in_stock=True,
    availability="In stock",
)
CONCERT = dict(
    title="Jazz night",
    venue="City Hall",
    location="Osaka",
    day="2026-05-02",
    date_quote="2026年5月2日",
)
FILTERS = {
    "news-watch": dict(query="city parks"),
    "deal-watch": dict(
        query="Alpha X1", product="Alpha X1", max_price=130, currency="EUR", market="Italy"
    ),
    "event-watch": dict(
        query="jazz Osaka",
        interest="jazz",
        location="Osaka",
        start_date="2026-04-20",
        end_date="2026-05-03",
    ),
}
DATA = {"news-watch": ARTICLE, "deal-watch": OFFER, "event-watch": CONCERT}


def result(skill, changes=None, url=URL):
    filters = SEARCHES[skill].model_validate_json(json.dumps(FILTERS[skill]))
    filters.on_day(TODAY)
    record = DATA[skill]
    page = " ".join(
        v for v in record.values() if isinstance(v, str) and v not in ("2026-04-18", "2026-05-02")
    )
    return filters.read(json.dumps(record | (changes or {})), url, page)


@pytest.mark.parametrize(
    ("skill", "changes"),
    [
        ("news-watch", {"published": "2025-04-18"}),
        ("news-watch", {"published": "2026-04-19"}),
        ("news-watch", {"excerpt": "A model invented this."}),
        ("event-watch", {"day": "2026-06-02"}),
        ("event-watch", {"location": "Tokyo"}),
        ("event-watch", {"venue": "Not the venue"}),
        ("deal-watch", {"price": 29.99, "price_quote": "29.99 EUR"}),
        ("deal-watch", {"price": 159}),
        ("deal-watch", {"currency": "USD"}),
        ("deal-watch", {"in_stock": False}),
    ],
)
def test_reject_unverified_or_unwanted_results(skill, changes):
    assert result(skill, changes) is None


def test_published_dates_use_original_page_evidence():
    for text in ["2026-04-19", "19 avril 2026", "April 19, 2026", "19.04.2026", "2026年4月19日"]:
        assert verified_date(text, text, TODAY)
        assert not verified_date(text, text, TODAY - timedelta(days=1))
    assert not verified_date("04/05/2026", "04/05/2026", date(2026, 5, 4))


@pytest.fixture
async def manager(tmp_path):
    if not available():
        pytest.skip("Requires scheduled skills")
    save_settings({"enabled_skills": json.dumps(list(SEARCHES)), "calendar_provider": "test"})
    service = SkillTasks(TaskStore(tmp_path / "scheduled.db"))
    service.start()
    yield service
    await service.stop()


async def request(manager, skill, filters, **extra):
    args = dict(action="create", title=skill, skill=skill, schedule=SCHEDULE, criteria=filters)
    cards = []
    reply = json.loads(await tools.call(manager, args | extra, frozenset(), cards.append))
    assert reply.get("approval_required"), reply
    assert not manager.store.entries()
    return cards[0]


async def history(manager, card):
    reply = await tools.call(
        manager, {"action": "history", "automation_id": card.key}, frozenset(), None
    )
    return json.loads(reply)["automations"][0]["history"]


@pytest.mark.parametrize("skill", list(FILTERS))
async def test_approval_first_read_new_match_and_deduplication(manager, skill, qtbot):
    initial = result(skill)
    assert initial is not None
    settings = {"enabled_skills": json.dumps(list(SEARCHES))}
    from roomkit.providers.gemini.realtime_config import build_live_config

    spec = tools.definition(settings, frozenset())
    live = build_live_config("gemini-4-live", tools=[spec])
    assert live.tools[0].function_declarations[0].name == "manage_automations"
    card = await request(manager, skill, FILTERS[skill], sites=["source.example"])
    assert "source.example" in explain(card)
    assert set(card.rule["allowed_tools"]) == {"web_search", "web_fetch"}
    service_calls = []

    async def read(filters, settings):
        service_calls.append(filters)
        return Scan(matches=[initial])

    manager.reader = read
    assert not service_calls
    report = await manager.commit(card)
    assert report["success"]
    day = (
        datetime.fromisoformat(report["started"]).astimezone(ZoneInfo(SCHEDULE["timezone"])).date()
    )
    assert service_calls[0].today == day
    assert (await history(manager, card))[0]["listings"][0]["url"] == URL
    assert not manager.store.notifications()
    if skill == "news-watch":
        duplicate = initial.model_copy(update={"url": URL + "-syndicated"})
    else:
        duplicate = initial
    other = initial.model_copy(
        update={
            "url": URL + "-new",
            **{
                "news-watch": {"headline": "More news"},
                "event-watch": {"title": "Second show"},
                "deal-watch": {"product": "Alpha X1"},
            }[skill],
        }
    )
    manager.reader = AsyncMock(return_value=Scan(matches=[duplicate, other]))
    for _ in range(2):
        row = manager.store.entries()[0]
        await manager.commit(card.model_copy(update={"change": local_change(row, "run_now")}))
    checks = await history(manager, card)
    assert len(checks[1]["listings"]) == 1 and checks[2]["listings"] == []
    stored = TaskStore(manager.store.path)
    ((alert, unread),) = stored.notifications()
    assert unread and alert.links == ((other.label, other.url),)
    row = SkillTaskRow(stored.entries()[0], stored.messages(card.key), {})
    qtbot.addWidget(row)


@pytest.mark.parametrize("skill", list(FILTERS))
async def test_missing_hosts_are_not_a_general_search(manager, skill):
    reply = await tools.call(
        manager,
        dict(
            action="create", title=skill, skill=skill, schedule=SCHEDULE, criteria=FILTERS[skill]
        ),
        frozenset(),
        None,
    )
    assert "sites" in json.loads(reply)["error"]


async def test_briefing_calendar_only_does_not_need_web_or_weather(manager, monkeypatch, qtbot):
    save_settings({"disabled_tools": json.dumps(["web_search", "web_fetch", "get_weather"])})
    calendar = SimpleNamespace(name=lambda: "test", events=AsyncMock(return_value=[]))
    provider = agenda_tools.Provider("Test", lambda: calendar)
    monkeypatch.setattr(agenda_tools, "providers", lambda name: {"test": provider})
    web_reader = AsyncMock()
    monkeypatch.setattr(web, "scan", web_reader)
    card = await request(manager, "morning-briefing", {"include_agenda": True})
    assert card.rule["allowed_tools"] == ["get_agenda"]
    assert "calendar" in explain(card).lower() and "Tasks model" not in explain(card)
    calendar.events.assert_not_called()
    check = await manager.commit(card)
    assert check["success"]
    assert "No events" in (await history(manager, card))[0]["briefing"]["agenda"]
    assert not manager.store.notifications()
    await manager.stop()
    row = manager.store.entries()[0]
    assert manager.store.replace(row, dict(row, next_run="2025-01-02T10:00:00Z"))
    manager.start()
    await until(lambda: bool(manager.store.notifications()))
    inbox = NotificationHistory(SimpleNamespace(notifications=lambda: []), manager.store)
    ((event, _),) = inbox.recent()
    assert event.briefing and not event.links
    assert "No events" in notification_tool.call(inbox, {}, frozenset(), None)
    assert "No events" not in notification_tool.call(inbox, {}, frozenset({"get_agenda"}), None)
    row = SkillTaskRow(manager.store.entries()[0], manager.store.messages(card.key), {})
    qtbot.addWidget(row)
    web_reader.assert_not_called()
    save_settings({"disabled_tools": json.dumps(["get_agenda"])})
    manager.settings_changed()
    assert manager.store.entries()[0]["state"] == "paused"


async def test_briefing_keeps_private_sources_out_of_news_and_preserves_partial_results(
    manager, monkeypatch
):
    calendar = AsyncMock(return_value="10:00 · Private meeting")
    weather = AsyncMock(side_effect=OSError("unavailable"))
    articles = AsyncMock(return_value=Scan(matches=[result("news-watch")]))
    monkeypatch.setattr(briefing, "_agenda", calendar)
    monkeypatch.setattr(briefing, "_forecast", weather)
    monkeypatch.setattr(web, "scan", articles)
    card = await request(
        manager,
        "morning-briefing",
        dict(include_agenda=True, weather_location="Osaka", query="city parks"),
        sites=["source.example"],
    )
    assert set(card.rule["allowed_tools"]) == {
        "web_search",
        "web_fetch",
        "get_agenda",
        "get_weather",
    }
    assert "Private" not in explain(card)
    assert "source.example" in explain(card) and "city parks" in explain(card)
    check = await manager.commit(card)
    assert check["success"] and "Some sources" in check["summary"]
    public = articles.await_args.args[0]
    assert type(public) is news.Criteria
    assert not any(word in public.page_request() for word in ("agenda", "Private", "Osaka"))
    (run,) = await history(manager, card)
    assert "Private meeting" in run["briefing"]["agenda"]
    assert run["listings"][0]["url"] == URL
    assert run["sources"][1]["status"] == "unavailable"


async def test_reject_missing_sections_and_unauthorized_sources(manager):
    for filters in [{}, {"query": "private"}, {"include_agenda": True}]:
        cards = []
        reply = await tools.call(
            manager,
            dict(
                action="create",
                title="Briefing",
                skill="morning-briefing",
                schedule=SCHEDULE,
                criteria=filters,
            ),
            frozenset({"get_agenda"}),
            cards.append,
        )
        assert "error" in json.loads(reply) and not cards
    card = await request(manager, "morning-briefing", dict(weather_location="Osaka"))
    save_settings({"disabled_tools": json.dumps(["get_weather"])})
    with pytest.raises(ValueError):
        manager.commit(card)
    assert not manager.store.entries()


async def test_existing_notifications_keep_their_title_after_migration(manager, monkeypatch):
    monkeypatch.setattr(briefing, "_agenda", AsyncMock(return_value="Personal appointment"))
    card = await request(manager, "morning-briefing", {"include_agenda": True})
    await manager.commit(card)
    row = manager.store.entries()[0]
    await manager.commit(card.model_copy(update={"change": local_change(row, "run_now")}))
    with closing(sqlite3.connect(manager.store.path)) as db, db:
        db.execute("ALTER TABLE messages DROP COLUMN title")
    for _ in range(2):
        [(event, unread)] = TaskStore(manager.store.path).notifications()
        assert event.title == card.rule["title"]
        assert "Personal appointment" in event.detail
        assert unread


async def test_sources_removed_from_a_briefing_cannot_leak_through_history(manager, monkeypatch):
    monkeypatch.setattr(briefing, "_agenda", AsyncMock(return_value="Personal appointment"))
    card = await request(manager, "morning-briefing", {"include_agenda": True})
    await manager.commit(card)
    row = manager.store.entries()[0]
    await manager.commit(card.model_copy(update={"change": local_change(row, "run_now")}))
    cards = []
    reply = await tools.call(
        manager,
        dict(
            action="update",
            automation_id=card.key,
            title="Weather only",
            criteria={"weather_location": "Nairobi"},
        ),
        frozenset(),
        cards.append,
    )
    assert json.loads(reply)["approval_required"]
    assert cards[0].rule["allowed_tools"] == ["get_weather"]
    manager.commit(cards[0])
    checks = await history(manager, card)
    assert all(check.get("withheld") for check in checks)
    assert "Personal appointment" not in str(checks)
    stored = NotificationHistory(
        SimpleNamespace(notifications=lambda: []), TaskStore(manager.store.path)
    )
    event, _ = stored.recent()[0]
    assert "Personal appointment" in event.detail
    assert event.title == card.rule["title"]
    for disabled in ([], ["get_agenda"]):
        save_settings({"disabled_tools": json.dumps(disabled)})
        shown = []
        output = notification_tool.call(stored, {}, frozenset(), shown.append)
        assert not json.loads(output)["notifications"]
        assert not shown


async def test_weather_uses_selected_backend_and_the_scheduled_day(manager, monkeypatch):
    import roomkit_tools

    selected = object()
    monkeypatch.setattr(briefing, "weather_backend", lambda settings: selected)
    day = datetime.now(ZoneInfo(SCHEDULE["timezone"])).date()
    provider = AsyncMock()
    provider.get_weather.return_value = {
        "data": {
            "daily": [
                dict(
                    day=(day - timedelta(days=1)).isoformat(),
                    temperature_min_c=1,
                    temperature_max_c=2,
                    condition="fog",
                ),
                dict(
                    day=day.isoformat(),
                    temperature_min_c=13,
                    temperature_max_c=24,
                    condition="mainly_clear",
                ),
            ],
            "location": "Nairobi",
        }
    }

    def build(*, backend):
        assert backend is selected
        return provider

    monkeypatch.setattr(roomkit_tools, "WeatherTool", build)
    card = await request(manager, "morning-briefing", {"weather_location": "Nairobi"})
    assert card.rule["allowed_tools"] == ["get_weather"]
    assert "weather service" in explain(card)
    check = await manager.commit(card)
    assert check["success"]
    provider.get_weather.assert_awaited_once_with("Nairobi")
    (report,) = await history(manager, card)
    assert report["briefing"]["forecast"] == "Nairobi · mainly clear · 13–24 °C"
    assert report["listings"] == []


async def test_weather_failure_is_reported_instead_of_a_fabricated_brief(manager, monkeypatch):
    monkeypatch.setattr(briefing, "_forecast", AsyncMock(side_effect=OSError("private value")))
    card = await request(manager, "morning-briefing", {"weather_location": "Osaka"})
    check = await manager.commit(card)
    assert not check["success"]
    assert "private value" not in str(await history(manager, card))
    assert not manager.store.notifications()
    monkeypatch.setattr(briefing, "_forecast", AsyncMock(return_value="Osaka · Rain"))
    row = manager.store.entries()[0]
    await manager.commit(card.model_copy(update={"change": local_change(row, "run_now")}))
    assert "Osaka" in manager.store.notifications()[0][0].briefing


async def test_real_briefing_review_and_activity_without_web(qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from roomkit_assistant.engine_state import EngineState
    from roomkit_assistant.widgets.main_window import MainWindow

    if not available():
        pytest.skip("Requires scheduled skills")
    save_settings(
        {"enabled_skills": '["morning-briefing"]', "disabled_tools": '["web_search","web_fetch"]'}
    )
    forecast = AsyncMock(return_value="Lisbon · clear · 12–19 °C")
    monkeypatch.setattr(briefing, "_forecast", forecast)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    engine = window._engine
    service = window.skill_tasks
    engine._set_state(EngineState.ACTIVE)
    service.start()
    try:
        raw = await engine._handle_tool_call(
            "manage_automations",
            dict(
                action="create",
                title="Day ahead",
                criteria={"weather_location": "Lisbon"},
                schedule=SCHEDULE,
            ),
        )
        assert json.loads(raw)["approval_required"]
        box = window.findChild(QMessageBox)
        assert "Lisbon" in box.text() and "Tasks model" not in box.informativeText()
        forecast.assert_not_called()
        next(b for b in box.buttons() if b.text() == "Start briefing").click()
        await until(lambda: service.store.entries()[0].get("history"))
        row = service.store.entries()[0]
        assert not window._agent_activity.inbox.unread_count
        from roomkit_assistant.skill_tasks.model import TaskReview

        await service.commit(
            TaskReview(key=row["automation_id"], change=local_change(row, "run_now"))
        )
        window._header.assistant.click()
        view = window.assistant_mode.alerts.card
        qtbot.waitUntil(view.isVisible)
        assert "Lisbon" in view.accessibleName()
        if not view.current:
            view.click()  # Select the adjacent result without stealing the approval card.
        assert view.current
        view.click()
        qtbot.waitUntil(window._agent_activity.inbox.isVisible)
        assert "Lisbon" in window._agent_activity.inbox.detail.toPlainText()
        assert window._agent_activity.inbox.unread_count == 0
    finally:
        await service.stop()
        engine._set_state(EngineState.IDLE)
        window.assistant_mode.snapshots.clear()


@pytest.mark.parametrize("skill", list(FILTERS))
async def test_public_page_to_saved_result_uses_only_approved_sources(skill, manager, monkeypatch):

    import roomkit_tools

    today = datetime.now(ZoneInfo(SCHEDULE["timezone"])).date()
    article_day = (today - timedelta(days=1)).isoformat()
    concert_day = (today + timedelta(days=8)).isoformat()
    data = {
        "news-watch": ARTICLE | dict(published=article_day, date_quote=article_day),
        "event-watch": CONCERT | dict(day=concert_day, date_quote=concert_day),
        "deal-watch": OFFER,
    }[skill]
    page = " ".join(
        str(value) for key, value in data.items() if key not in ("price", "day", "published")
    )
    search, fetch, provider = AsyncMock(), AsyncMock(), AsyncMock()
    provider.name = "mock"
    search.search.return_value = {
        "data": {
            "payload": {
                "kind": "results",
                "results": [
                    {"url": "https://outside.example/private"},
                    {"url": URL + "?utm_source=test"},
                ],
            }
        }
    }
    fetch.fetch.return_value = {"data": {"http_ok": True, "content": page, "final_url": URL}}
    provider.generate.return_value = SimpleNamespace(content=json.dumps(data))
    monkeypatch.setattr(roomkit_tools, "WebSearchTool", lambda **kw: search)
    monkeypatch.setattr(roomkit_tools, "WebFetchTool", lambda: fetch)
    monkeypatch.setattr(web, "search_backend", lambda settings: object())
    monkeypatch.setattr(web, "create_ai_provider", lambda *a, **kw: provider)
    filters = dict(FILTERS[skill])
    if skill == "event-watch":
        filters.update(start_date=today.isoformat(), end_date=concert_day, query="jazz")
    card = await request(manager, skill, filters, sites=["source.example"])
    search.search.assert_not_called()
    check = await manager.commit(card)
    assert check["success"]
    (saved,) = await history(manager, card)
    assert saved["listings"][0]["url"] == URL
    assert saved["sources"] == [{"site": "source.example", "url": URL, "status": "matched"}]
    search.search.assert_awaited_once_with(
        "site:source.example " + FILTERS[skill]["query"], limit=5
    )
    assert fetch.fetch.await_count == 1
    assert str(today) in provider.generate.await_args.args[0].messages[0].content
    provider.close.assert_awaited_once()
