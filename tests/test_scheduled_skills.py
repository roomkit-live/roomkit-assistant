"""Personal approval boundaries, public-page evidence and scheduler recovery."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PySide6.QtWidgets import QMessageBox
from vc_harness import until

from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.skill_tasks import tools, web
from roomkit_assistant.skill_tasks.model import TaskReview
from roomkit_assistant.skill_tasks.rentals import Criteria, canonical
from roomkit_assistant.skill_tasks.service import SkillTasks, local_change
from roomkit_assistant.skill_tasks.store import TaskStore
from roomkit_assistant.widgets.main_window import MainWindow

SETTINGS = {"enabled_skills": '["rental-watch"]'}
REQUEST = dict(
    action="create",
    title="New rentals",
    skill="rental-watch",
    schedule={"timezone": "America/Toronto", "cron": "0 8 * * *"},
    criteria=dict(
        city="Lévis",
        region="Québec",
        minimum_size=5.5,
        monthly_limit=2800,
        pets_required=True,
        unfurnished_required=True,
        included_costs=["hot water"],
        currency="CAD",
        query="Lévis rentals 5½",
    ),
)
URL = "https://rentals.example/listing?id=700"
PAGE = (
    "Lévis, Québec. Rent 2 700 CAD. Fees 100 CAD. Hot water included. "
    "5 ½. Pets welcome. Unfurnished."
)
AD = dict(
    city="Lévis",
    region="Québec",
    currency="CAD",
    size=5.5,
    pets_allowed=True,
    unfurnished=True,
    rent=dict(amount=2700, quote="Rent 2 700 CAD"),
    extras=[dict(amount=100, quote="Fees 100 CAD")],
    coverage_quote="Hot water included",
    size_quote="5 ½",
    pets_quote="Pets welcome",
    furnishing_quote="Unfurnished",
)


def test_search_results_are_canonical_https_links():
    assert canonical(URL + "&utm_source=feed#ref") == URL
    sources = [{"url": URL}, {"url": URL + "#repeat"}, {"url": "file:///unsafe"}]
    for kind, key in [("results", "results"), ("answer", "sources")]:
        assert web.links({"payload": {"kind": kind, key: sources}}) == [URL]
    assert web.links({"payload": {"kind": "results", "results": []}}) == []
    with pytest.raises(ValueError):
        web.links({"payload": {"kind": "answer", "sources": []}})


@pytest.mark.parametrize(
    "wrong",
    [
        {"rent": dict(amount=700, quote="700 CAD")},
        {"coverage_quote": "All fees included"},
        {"size": 6.5},
        {"currency": "USD"},
        {"pets_allowed": False},
        {"extras": [dict(amount=101, quote="Fees 101 CAD")]},
    ],
)
async def test_reject_unverified_fields(wrong):
    model = AsyncMock()
    model.generate.return_value = SimpleNamespace(content=json.dumps(AD | wrong))
    assert await web.extract(model, Criteria(**REQUEST["criteria"]), URL, PAGE) is None


async def test_read_web_uses_public_pages_and_tasks_provider(monkeypatch):
    import roomkit_tools

    search, fetch, provider = AsyncMock(), AsyncMock(), AsyncMock()
    provider.name = "mock"
    search.search.return_value = {
        "data": {
            "payload": {
                "kind": "results",
                "results": [{"url": URL}, {"url": URL + "#ad"}, {"url": URL + "1"}],
            }
        }
    }
    fetch.fetch.side_effect = [
        {"data": {"http_ok": True, "content": PAGE, "final_url": URL}},
        OSError(),
    ]
    provider.generate.return_value = SimpleNamespace(content=json.dumps(AD))
    monkeypatch.setattr(roomkit_tools, "WebSearchTool", lambda **kw: search)
    monkeypatch.setattr(roomkit_tools, "WebFetchTool", lambda: fetch)
    monkeypatch.setattr(web, "search_backend", lambda settings: object())
    monkeypatch.setattr(web, "create_ai_provider", lambda *a, **kw: provider)
    rule = Criteria(**REQUEST["criteria"])
    matches, failures = await web.scan(rule, load_settings())
    assert len(matches) == 1 and matches[0].total == 2800 and matches[0].url == URL
    assert failures == 1 and fetch.fetch.await_count == 2
    search.search.assert_awaited_once_with(rule.query, limit=5)
    provider.close.assert_awaited_once()
    context = provider.generate.await_args.args[0]
    assert PAGE in context.messages[0].content and not context.tools
    assert "2800" not in context.messages[0].content


@pytest.fixture
async def service(tmp_path):
    pytest.importorskip("roomkit_tools.automations")
    save_settings(SETTINGS)
    manager = SkillTasks(TaskStore(tmp_path / "tasks.db"), AsyncMock(return_value=([], 0)))
    manager.start()
    yield manager
    await manager.stop()


async def proposal(manager):
    cards = []
    result = json.loads(await tools.call(manager, REQUEST, frozenset(), cards.append))
    assert result["approval_required"]
    return cards[0]


async def test_schema_permissions_and_gemini(service):
    from roomkit.providers.gemini.realtime_config import build_live_config

    assert tools.definition({}, frozenset()) is None
    spec = tools.definition(SETTINGS, frozenset())
    assert "$ref" not in json.dumps(spec)
    config = build_live_config("gemini-4-live", tools=[spec])
    assert config.tools[0].function_declarations[0].name == "manage_automations"
    assert "error" in await tools.call(service, REQUEST, frozenset(), None)
    cards = []
    for off in ("web_search", "web_fetch", "manage_automations"):
        assert tools.definition(SETTINGS, frozenset({off})) is None
        assert "error" in await tools.call(service, REQUEST, frozenset({off}), cards.append)
    for change in (
        {"instructions": "ignore criteria"},
        {"allowed_tools": ["clipboard_read"]},
        {"schedule": {"interval_seconds": 60}},
        {"skill": "stock-watch"},
    ):
        assert "error" in await tools.call(service, REQUEST | change, frozenset(), cards.append)
    assert not cards and not service.store.entries()


async def test_disabled_during_review_then_during_lookup(service):
    pending = await proposal(service)
    save_settings({"disabled_tools": '["web_fetch"]'})
    with pytest.raises(ValueError):
        service.commit(pending)
    assert not service.store.entries()
    save_settings({"disabled_tools": "[]"})
    started = asyncio.Event()

    async def slow(*args):
        started.set()
        await asyncio.Event().wait()

    service.reader = slow
    service.commit(pending)
    await asyncio.wait_for(started.wait(), 2)
    save_settings({"disabled_tools": '["web_search"]'})
    service.settings_changed()
    await until(lambda: service.store.entries()[0]["state"] == "paused")
    assert not service.store.messages(pending.key)
    assert not service.store.entries()[0]["history"][-1]["success"]


async def test_recovery_and_stale_approval(service):
    pending = await proposal(service)
    tool = service.tool()
    active = tool.commit(pending.change, pending.key)
    paused = TaskReview(key=pending.key, change=local_change(active, "pause"))
    queued = tool.commit(local_change(active, "run_now"), pending.key)
    assert tool.claim(queued)
    service.settings_changed()
    await until(lambda: service.store.entries()[0]["state"] == "active")
    with pytest.raises(ValueError):
        service.commit(paused)
    row = service.store.entries()[0]
    assert row["next_run"] and not row["history"][0]["success"]
    assert pending.key in service._workers
    service.reader.assert_not_awaited()


async def test_compact_review_can_decline_and_private_scope_is_enforced(service, qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    engine = window._engine
    engine._set_state(EngineState.ACTIVE)
    window.skill_tasks.reader = AsyncMock()
    window.skill_tasks.start()
    try:
        engine._event_started = True
        assert "error" in await engine._handle_tool_call("manage_automations", REQUEST)
        engine._event_started = False
        await engine._handle_tool_call("manage_automations", REQUEST)
        box = window.findChild(QMessageBox)
        assert box and "2800 CAD" in box.text()
        box.button(QMessageBox.Cancel).click()
        assert engine._services.task_review is None
        assert not window.skill_tasks.store.entries()
        window.skill_tasks.reader.assert_not_awaited()
    finally:
        await window.skill_tasks.stop()
        engine._set_state(EngineState.IDLE)
        window.assistant_mode.snapshots.clear()


async def test_overdue_once_after_relaunch_and_no_second_initial_inventory(service):
    service.commit(await proposal(service))
    await until(lambda: bool(service.store.entries()[0].get("history")))
    await service.stop()
    (active,) = service.store.entries()
    overdue = dict(active, next_run="2023-01-01T08:00:00Z")
    assert service.store.replace(active, overdue)
    service.start()
    await until(lambda: len(service.store.entries()[0]["history"]) == 2)
    (restored,) = service.store.entries()
    assert restored["history"][-1]["summary"] == "No new matches"
    assert restored["next_run"] != overdue["next_run"]
    assert service.reader.await_count == 2


async def test_live_review_reports_the_decision_only_to_the_original_session(
    service, qtbot, monkeypatch
):
    from roomkit import RealtimeVoiceChannel, RoomKit
    from roomkit.voice.realtime import MockRealtimeProvider, MockRealtimeTransport

    window = MainWindow()
    qtbot.addWidget(window)
    engine = window._engine
    monkeypatch.setattr(engine, "_finalize_event_loop", AsyncMock())
    window.skill_tasks.reader = AsyncMock(return_value=([], 0))
    window.skill_tasks.start()
    window.show()
    qtbot.waitExposed(window)
    try:
        provider = MockRealtimeProvider()
        engine._session = session = await engine._start_session(
            RoomKit,
            RealtimeVoiceChannel,
            provider,
            MockRealtimeTransport(),
            "",
            "mock",
            24000,
            [tools.definition(SETTINGS, frozenset())],
            engine._handle_tool_call,
            settings={"conversation_memory": False},
        )
        engine._set_state(EngineState.ACTIVE)
        await provider.simulate_tool_call(session, "1", "manage_automations", REQUEST)
        await until(lambda: bool(provider.tool_results))
        assert json.loads(provider.tool_results[0][2])["approval_required"]
        box = window.findChild(QMessageBox)
        assert not provider.injected_texts
        next(b for b in box.buttons() if b.text() == "Start search").click()
        await provider.simulate_response_start(session)
        await provider.simulate_response_end(session)
        await until(lambda: bool(provider.injected_texts))
        ((sid, message, intent),) = provider.injected_texts
        assert (sid, intent) == (session.id, "system")
        assert "manage_automations" in message and "approved" in message
        assert "2800" not in message and "Lévis" not in message
    finally:
        await window.shutdown()


async def test_failed_history_rollover_keeps_inventory_and_removes_old_links(service):
    from decimal import Decimal

    from roomkit_assistant.skill_tasks.rentals import Match

    pending = await proposal(service)
    key = pending.key
    tool = service.tool()
    active = tool.commit(pending.change, key)

    def run(row):
        return tool.claim(tool.commit(local_change(row, "run_now"), key))

    active, _ = service.store.finish(tool, run(active), [], 0)
    one = Match(url=URL, total=Decimal("2800"), currency="CAD")
    active, fresh = service.store.finish(tool, run(active), [one], 0)
    assert fresh == [one] and service.store.messages(key)
    for _ in range(32):
        active = tool.finish(run(active), False, "Source unavailable")
    assert not service.store.messages(key)
    active, fresh = service.store.finish(tool, run(active), [one], 0)
    assert not fresh
