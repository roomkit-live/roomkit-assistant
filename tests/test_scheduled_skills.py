"""Personal approval boundaries, public-page evidence and scheduler recovery."""

import asyncio
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QMessageBox
from vc_harness import until

from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.skill_tasks import tools, web
from roomkit_assistant.skill_tasks.model import TaskReview
from roomkit_assistant.skill_tasks.rentals import Criteria
from roomkit_assistant.skill_tasks.search import canonical
from roomkit_assistant.skill_tasks.service import SkillTasks, local_change
from roomkit_assistant.skill_tasks.sources import Scan, Source, links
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
        assert links({"payload": {"kind": kind, key: sources}}) == [URL]
    assert links({"payload": {"kind": "results", "results": []}}) == []
    with pytest.raises(ValueError):
        links({"payload": {"kind": "answer", "sources": []}})


@pytest.mark.parametrize(
    "wrong",
    [
        {"rent": dict(amount=700, quote="700 CAD")},
        {"coverage_quote": "All fees included"},
        {"size": 6.5},
        {"size_unit": "bedrooms"},
        {"currency": "USD"},
        {"pets_allowed": False},
        {"extras": [dict(amount=101, quote="Fees 101 CAD")]},
    ],
)
async def test_reject_unverified_fields(wrong):
    model = AsyncMock()
    model.generate.return_value = SimpleNamespace(content=json.dumps(AD | wrong))
    assert await web.extract(model, Criteria(**REQUEST["criteria"]), URL, PAGE) is None


def test_area_without_administrative_region():
    filters = REQUEST["criteria"] | dict(
        city="Osaka",
        currency="JPY",
        minimum_size=120,
        size_unit="m²",
        monthly_limit=320000,
        query="大阪 賃貸 120㎡",
    )
    del filters["region"]
    search = Criteria(**filters)
    ad = AD | dict(
        city="Osaka",
        region="",
        currency="JPY",
        size=125,
        size_unit="m²",
        size_quote="125 m²",
        rent=dict(amount=220000, quote="220000 JPY"),
        extras=[],
    )
    page = "Osaka 125 m². 220000 JPY. Hot water included. Pets welcome. Unfurnished."
    result = search.read(json.dumps(ad), URL, page)
    assert result.total == 220000
    assert "120+ m²" in search.preview.target and "None" not in search.preview.target
    assert not search.read(json.dumps(ad | {"size_unit": "ft²"}), URL, page)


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
    scan = await web.scan(rule, load_settings())
    matches, failures = scan.matches, scan.failures
    assert len(matches) == 1 and matches[0].total == 2800 and matches[0].url == URL
    assert failures == 1 and fetch.fetch.await_count == 2
    search.search.assert_awaited_once_with(rule.query, limit=5)
    provider.close.assert_awaited_once()
    context = provider.generate.await_args.args[0]
    assert PAGE in context.messages[0].content and not context.tools
    assert "2800" not in context.messages[0].content

    # An unreadable response must not count as a successful empty search.
    search.search.return_value["data"]["payload"]["results"] = [{"url": URL}]
    fetch.fetch.side_effect = None
    fetch.fetch.return_value = {"data": {"http_ok": True, "content": PAGE, "final_url": URL}}
    provider.generate.return_value = SimpleNamespace(content=json.dumps(REQUEST["criteria"]))
    assert (await web.scan(rule, load_settings())).failed
    provider.generate.return_value = SimpleNamespace(content="null")
    empty = await web.scan(rule, load_settings())
    assert not empty.failed and not empty.matches


@pytest.fixture
async def service(tmp_path):
    pytest.importorskip("roomkit_tools.automations")
    save_settings(SETTINGS)
    manager = SkillTasks(TaskStore(tmp_path / "tasks.db"), AsyncMock(return_value=Scan()))
    manager.start()
    yield manager
    await manager.stop()


async def proposal(manager):
    cards = []
    result = json.loads(await tools.call(manager, REQUEST, frozenset(), cards.append))
    assert result["approval_required"]
    assert "Results will follow here" in result["instruction"]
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


async def test_gemini_exposes_only_enabled_search_fields(service):
    from roomkit.providers.gemini.realtime_config import build_live_config

    def parameters(*names):
        spec = tools.definition({"enabled_skills": json.dumps(names)}, frozenset())
        cfg = build_live_config("gemini-4-live", tools=[spec])
        declaration = cfg.tools[0].function_declarations[0]
        return declaration.model_dump(mode="json", exclude_none=True)["parameters"]["properties"]

    both = parameters("job-watch", "rental-watch")
    assert set(both["skill"]["enum"]) == {"job-watch", "rental-watch"}
    assert both["criteria"]["required"] == ["query"]
    assert {"role", "work_mode", "size_unit", "monthly_limit"} <= both["criteria"][
        "properties"
    ].keys()
    jobs = parameters("job-watch")
    assert jobs["skill"]["enum"] == ["job-watch"]
    assert set(jobs["criteria"]["required"]) == {"query", "location", "role"}
    assert "sites" in jobs and "sites" not in jobs["criteria"]["properties"]
    assert "monthly_limit" not in jobs["criteria"]["properties"]
    assert "location" not in parameters("rental-watch")["criteria"]["properties"]


async def test_skills_do_not_share_authorization(service):
    save_settings({"enabled_skills": '["job-watch", "rental-watch"]'})
    rental = await proposal(service)
    service.commit(rental)
    jobs = REQUEST | dict(
        title="New jobs",
        skill="job-watch",
        sites=["careers.example"],
        criteria=dict(role="Designer", location="Accra", query="Accra design jobs"),
    )
    cards = []

    async def call(**args):
        return json.loads(await tools.call(service, args, frozenset(), cards.append))

    assert "error" in await call(**(REQUEST | {"skill": "job-watch"}))
    assert "error" in await call(action="update", automation_id=rental.key, skill="job-watch")
    assert not cards
    assert "error" in await call(**(jobs | {"sites": []}))
    assert "error" in await call(**(jobs | {"sites": ["https://careers.example/path"]}))
    assert not cards
    assert (await call(**jobs))["approval_required"]
    job = cards.pop()
    service.commit(job)
    await until(lambda: all(row.get("history") for row in service.store.entries()))
    assert len((await call(action="list"))["automations"]) == 2
    assert (await call(**jobs))["automation_id"] == job.key
    save_settings({"enabled_skills": '["job-watch"]'})
    service.settings_changed()
    states = {row["automation_id"]: row["state"] for row in service.store.entries()}
    assert states == {rental.key: "paused", job.key: "active"}
    (visible,) = (await call(action="list"))["automations"]
    assert visible["automation_id"] == job.key
    for action in ("status", "history", "run_now", "resume", "remove"):
        assert "error" in await call(action=action, automation_id=rental.key)
    assert not cards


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
    # Earlier versions wrote query last. Field order must not reset the inventory.
    rule = active["proposal"].copy()
    fields = json.loads(rule["instructions"])
    fields["query"] = fields.pop("query")
    rule["instructions"] = json.dumps(fields)
    overdue = dict(active, proposal=rule, next_run="2023-01-01T08:00:00Z")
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
    release = asyncio.Event()

    async def read(rule, _settings):
        await release.wait()
        return Scan([rule.read(json.dumps(AD), URL, PAGE)])

    window.skill_tasks.reader = AsyncMock(side_effect=read)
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
        await provider.simulate_response_start(session)
        release.set()
        await until(lambda: bool(window.skill_tasks.store.entries()[0].get("history")))
        await provider.simulate_response_end(session)
        await until(lambda: len(provider.injected_texts) == 2)
        sid, report, intent = provider.injected_texts[-1]
        assert (sid, intent) == (session.id, "system")
        key = window.skill_tasks.store.entries()[0]["automation_id"]
        assert f"action=history automation_id={key}" in report
        assert URL not in report and "2800" not in report
        await provider.simulate_tool_call(
            session, "2", "manage_automations", {"action": "history", "automation_id": key}
        )
        await until(lambda: len(provider.tool_results) == 2)
        assert URL in provider.tool_results[-1][2]
        window.skill_tasks.reader.assert_awaited_once()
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

    active, _ = service.store.finish(tool, run(active), Scan())
    one = Match(url=URL, total=Decimal("2800"), currency="CAD")
    visit = Source(site="rentals.example", url=URL, status="matched")
    active, fresh = service.store.finish(tool, run(active), Scan([one], [visit]))
    assert fresh == [one] and service.store.messages(key)
    [(notice, unread)] = service.store.notifications()
    assert unread and notice.links == ((one.label, one.url),)
    service.store.set_notifications([notice], False)
    assert TaskStore(service.store.path).notifications() == [(notice, False)]
    assert service.store.sources(key)[active["history"][-1]["started"]] == [visit]
    for _ in range(32):
        active = tool.finish(run(active), False, "Source unavailable")
    assert not service.store.messages(key) and not service.store.sources(key)
    assert not service.store.notifications()
    active, fresh = service.store.finish(tool, run(active), Scan([one]))
    assert not fresh


@pytest.mark.parametrize("mode", ["after_failure", "after_edit", "unchanged"])
async def test_recovery_daily(service, mode):
    from decimal import Decimal

    from roomkit_assistant.skill_tasks.rentals import Match

    pending = await proposal(service)
    if mode == "after_failure":
        service.reader.return_value = Scan(
            [], [Source(site="rentals.example", status="search failed")]
        )
    await service.commit(pending)
    active = service.store.entries()[0]
    assert active["history"][-1]["success"] == (mode != "after_failure")
    if mode == "after_edit":
        cards = []
        reply = await tools.call(
            service,
            dict(
                action="update",
                automation_id=pending.key,
                criteria=REQUEST["criteria"] | dict(monthly_limit=2900),
            ),
            frozenset(),
            cards.append,
        )
        assert json.loads(reply)["approval_required"], reply
        service.commit(cards[0])
    await service.stop()
    one = Match(url=URL, total=Decimal("2850" if mode == "after_edit" else "2600"), currency="CAD")
    visit = Source(site="rentals.example", url=URL, status="matched")
    service.reader.return_value = Scan([one], [visit])
    for _ in range(2):
        active = service.store.entries()[0]
        assert service.store.replace(active, dict(active, next_run="2023-01-01T08:00:00Z"))
        service.start()
        await until(
            lambda previous=active: (
                len(service.store.entries()[0]["history"]) > len(previous["history"])
            )
        )
        await service.stop()
    assert len(service.store.notifications()) == 1


@pytest.mark.parametrize(
    "page, changes",
    [
        (PAGE.replace("Lévis, Québec", "Winnipeg, Manitoba"), {}),
        (PAGE.replace("5 ½.", "2 rooms. 5 ½ miles from downtown."), {}),
        (PAGE.replace("5 ½.", "15 ½."), {}),
        (PAGE.replace("5 ½.", "5 ½ bedrooms."), {"size_quote": "5 ½ bedrooms"}),
        (
            PAGE.replace("CAD", "USD"),
            {
                "rent": dict(amount=2700, quote="Rent 2 700 USD"),
                "extras": [dict(amount=100, quote="Fees 100 USD")],
            },
        ),
        ("Winnipeg. " + PAGE, {"location_quote": "Winnipeg"}),
    ],
)
def test_listing_requires_evidence_in_context(page, changes):
    criteria = Criteria(**REQUEST["criteria"])
    assert criteria.read(json.dumps(AD | changes), URL, page) is None


async def restarted(service, monkeypatch):
    """The approved schedule after its first check, overdue, in a manager not started yet."""
    monkeypatch.setattr("roomkit_assistant.skill_tasks.service._RETRY_SECONDS", 0.05)
    service.commit(await proposal(service))
    await until(lambda: bool(service.store.entries()[0].get("history")))
    await service.stop()
    (row,) = service.store.entries()
    assert service.store.replace(row, dict(row, next_run="2023-01-01T08:00:00Z"))
    manager = SkillTasks(TaskStore(service.store.path), AsyncMock(return_value=Scan()))
    notices = []
    manager.failed.connect(notices.append)
    return manager, notices, row["automation_id"]


def checks(manager, key):
    return len(manager.store.get(key)["history"])


async def test_an_unreadable_schedule_does_not_stop_the_others(service, monkeypatch):
    manager, notices, key = await restarted(service, monkeypatch)
    with closing(sqlite3.connect(manager.store.path)) as db, db:
        for name, snapshot in (("cut", '{"automation_id":'), ("other", '{"automation_id":"x"}')):
            db.execute(
                "INSERT INTO jobs(id,snapshot,profile_id) VALUES(?,?,'conversation')",
                (name, snapshot),
            )
    manager.start()
    try:
        await until(lambda: checks(manager, key) == 2)
        manager.settings_changed()
        assert notices == ["Could not restore a scheduled skill. Check Automations."]
        with closing(sqlite3.connect(manager.store.path)) as db:
            assert db.execute("SELECT count(*) FROM jobs").fetchone() == (3,)  # kept
    finally:
        await manager.stop()


@pytest.mark.parametrize("started", [False, True])
async def test_a_busy_database_delays_a_schedule(service, monkeypatch, started):
    manager, notices, key = await restarted(service, monkeypatch)
    with closing(sqlite3.connect(manager.store.path, isolation_level=None)) as db:
        if started:
            db.execute("BEGIN IMMEDIATE")  # reads work, the claim does not
        else:
            db.execute("BEGIN EXCLUSIVE")
        manager.start()
        await asyncio.sleep(0.4)
        manager.reader.assert_not_awaited()
        db.execute("ROLLBACK")
    try:
        await until(lambda: checks(manager, key) == 2)
        assert manager.store.get(key)["state"] == "active" and key in manager._workers
        assert not notices
    finally:
        await manager.stop()


async def test_a_schedule_another_copy_of_the_app_holds_is_tried_again(service, monkeypatch):
    manager, notices, key = await restarted(service, monkeypatch)
    lock = QLockFile(f"{manager.store.path}.{key}.lock")
    assert lock.tryLock(0)
    manager.start()
    try:
        await asyncio.sleep(0.2)
        manager.reader.assert_not_awaited()
        lock.unlock()
        await until(lambda: checks(manager, key) == 2)
        assert not notices
    finally:
        lock.unlock()
        await manager.stop()


async def test_a_worker_that_stops_says_so(service, monkeypatch):
    manager, notices, key = await restarted(service, monkeypatch)
    monkeypatch.setattr(manager, "tool", Mock(side_effect=RuntimeError("private detail")))
    manager.start()
    try:
        await until(lambda: bool(notices))
        assert notices == ["A scheduled skill stopped. Check Automations."]
        assert key not in manager._workers
    finally:
        await manager.stop()
