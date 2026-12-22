"""Scheduled skills use the conversation's grants and retain their originating profile."""

import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from vc_harness import until

from roomkit_assistant import desktop_profiles
from roomkit_assistant.agent_profiles import CONVERSATION, AgentLibrary, AgentProfile
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.notifications import NotificationHistory
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.skill_tasks import news, tools
from roomkit_assistant.skill_tasks.model import TaskReview
from roomkit_assistant.skill_tasks.service import SkillTasks, local_change
from roomkit_assistant.skill_tasks.sources import Scan
from roomkit_assistant.skill_tasks.store import TaskStore

TOOLS = ("manage_automations", "show_card", "list_notifications", "web_search", "web_fetch")
AGENT = AgentProfile(id="a" * 32, name="Research", tools=(*TOOLS, "skill:news-watch"))
OTHER = AgentProfile(id="b" * 32, name="Other", tools=AGENT.tools)
NEWS = dict(
    action="create",
    title="Parks",
    skill="news-watch",
    schedule={"cron": "0 8 * * *", "timezone": "America/Toronto"},
    criteria={"query": "city parks"},
    sites=["source.example"],
)
JOB = dict(
    NEWS,
    title="Jobs",
    skill="job-watch",
    criteria={"query": "Accra design jobs", "role": "Designer", "location": "Accra"},
)


def profiles(*agents):
    library = AgentLibrary(profiles=(*AgentLibrary().profiles, *agents))
    save_settings({"agent_profiles": library.model_dump_json()})


async def session(engine, agent):
    scoped = desktop_profiles.session_settings(load_settings(), agent, typed=True)
    engine._session_settings = scoped
    await engine._setup_tools(scoped)
    engine._set_state(EngineState.ACTIVE)


@pytest.fixture
async def engine(tmp_path, qapp):
    pytest.importorskip("roomkit_tools.automations")
    profiles(AGENT, OTHER)
    save_settings({"enabled_skills": '["news-watch","job-watch"]'})
    engine = Engine()
    manager = SkillTasks(TaskStore(tmp_path / "tasks.db"), AsyncMock(return_value=Scan()))
    engine.skill_tasks = manager
    manager.start()
    await session(engine, AGENT)
    try:
        yield engine
    finally:
        await manager.stop()
        engine._set_state(EngineState.IDLE)


async def call(engine, **args):
    return json.loads(await engine._dispatch_tool_call("manage_automations", args))


async def propose(engine):
    assert (await call(engine, **NEWS))["approval_required"]
    return engine._services.task_review


async def test_profile_cannot_propose_another_globally_enabled_skill(engine):
    spec = next(t for t in engine._toolset.all if t["name"] == "manage_automations")
    assert spec["parameters"]["properties"]["skill"]["enum"] == ["news-watch"]
    assert "error" in await call(engine, **JOB)
    assert "error" in await call(engine, **NEWS, profile_id=OTHER.id)
    assert engine._services.task_review is None


async def test_revocation_during_review(engine):
    review = await propose(engine)
    with pytest.raises(ValueError):
        engine.skill_tasks.commit(review.model_copy(update={"profile_id": None}))
    profiles(OTHER)
    with pytest.raises(ValueError):
        engine.skill_tasks.commit(review)
    assert not engine.skill_tasks.store.entries()


async def test_revocation_pauses_an_approved_search(engine):
    manager = engine.skill_tasks
    await manager.commit(await propose(engine))
    profiles(OTHER)
    manager.settings_changed()
    assert manager.store.entries()[0]["state"] == "paused"


@pytest.mark.parametrize("stage", ["queued", "reading"])
async def test_recheck_permissions_without_an_open_settings_panel(engine, stage):
    manager = engine.skill_tasks

    async def revoke(rule, settings):
        profiles(OTHER)
        return Scan()

    manager.reader.side_effect = revoke
    review = await propose(engine)
    report = manager.commit(review)
    if stage == "queued":
        profiles(OTHER)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(report, 2)
    assert manager.reader.await_count == (1 if stage == "reading" else 0)
    (row,) = manager.store.entries()
    assert row["state"] == "paused"
    assert not any(check["success"] for check in row.get("history", []))
    assert not manager.store.messages(review.key)


def local(row, action):
    return TaskReview(key=row["automation_id"], change=local_change(row, action))


@pytest.mark.parametrize("revoked", ["web_fetch", "manage_automations", "skill:news-watch"])
async def test_revocation_during_run_discards_results_and_requires_manual_resume(engine, revoked):
    manager = engine.skill_tasks
    started = asyncio.Event()

    async def block(rule, settings):
        assert settings[desktop_profiles.SETTING] == AGENT.id
        assert json.loads(settings["enabled_skills"]) == ["news-watch"]
        started.set()
        await asyncio.Event().wait()

    manager.reader = block
    report = manager.commit(await propose(engine))
    await asyncio.wait_for(started.wait(), 2)
    profiles(AGENT.model_copy(update={"tools": tuple(t for t in AGENT.tools if t != revoked)}))
    manager.settings_changed()
    await until(lambda: manager.store.entries()[0]["state"] == "paused")
    (row,) = manager.store.entries()
    assert not row["history"][-1]["success"]
    assert not manager.store.messages(row["automation_id"])
    assert not manager.store.notifications()
    with pytest.raises(asyncio.CancelledError):
        await report
    with pytest.raises(ValueError):
        manager.commit(local(row, "resume"))
    profiles(AGENT)
    manager.settings_changed()
    assert manager.store.entries()[0]["state"] == "paused"
    manager.commit(local(row, "resume"))
    assert manager.store.entries()[0]["state"] == "active"


async def test_session_cannot_expand_and_revocations_take_effect_before_settings_signal(engine):
    manager = engine.skill_tasks
    profiles(AGENT.model_copy(update={"tools": (*AGENT.tools, "skill:job-watch")}))
    assert "error" in await call(engine, **JOB)
    pending = await propose(engine)
    profiles(AGENT.model_copy(update={"tools": tuple(t for t in AGENT.tools if t != "show_card")}))
    with pytest.raises(ValueError):
        manager.commit(pending)
    assert "error" in await call(engine, **NEWS)
    profiles(AGENT)
    await manager.commit(pending)
    save_settings({"agent_profiles": "invalid"})
    assert "error" in await call(engine, action="list")
    manager.settings_changed()
    (paused,) = manager.store.entries()
    assert paused["state"] == "paused"
    manager.commit(local(paused, "remove"))
    assert not manager.store.entries()


async def test_isolate_approvals_duplicates_history_and_alerts_between_profiles(engine):
    manager = engine.skill_tasks
    engine.notifications = NotificationHistory(
        SimpleNamespace(notifications=lambda: []), manager.store
    )
    await session(engine, AGENT)
    first = await propose(engine)
    await manager.commit(first)
    key = first.key
    assert (await call(engine, **NEWS))["automation_id"] == key
    manager.reader.return_value = Scan(
        matches=[
            news.Match(
                headline="Park opens",
                published=date(2026, 5, 1),
                excerpt="New park",
                url="https://source.example/news",
            )
        ]
    )
    row = manager.store.entries()[0]
    check = await manager.commit(local(row, "run_now"))
    assert manager.store.notifications()[0][0].profile_id == AGENT.id

    async def inbox():
        return json.loads(await engine._dispatch_tool_call("list_notifications", {}))

    def report():
        return tools.read_report(
            manager, key, check["started"], engine.disabled_tools, session=engine._session_settings
        )

    assert (await inbox())["total"] == 1
    assert "Park opens" in report()
    assert len((await call(engine, action="list"))["automations"]) == 1
    await session(engine, OTHER)
    assert (await inbox())["total"] == 0
    assert "error" in report()
    assert (await call(engine, action="list"))["automations"] == []
    for action in ("status", "history", "update", "run_now", "pause", "remove"):
        assert "error" in await call(engine, action=action, automation_id=key)
    other = await propose(engine)
    await manager.commit(other)
    assert first.key != other.key
    assert [r["automation_id"] for r in (await call(engine, action="list"))["automations"]] == [
        other.key
    ]
    assert len(manager.store.entries()) == 2
    profiles(AGENT)
    manager.settings_changed()
    assert manager.store.entries(OTHER.id)[0]["state"] == "paused"
    assert manager.store.entries(AGENT.id)[0]["state"] == "active"


async def test_restart_uses_original_profile_even_if_default_changes(engine):
    manager = engine.skill_tasks
    await manager.commit(await propose(engine))
    await manager.stop()
    save_settings({desktop_profiles.SETTING: OTHER.id})
    profiles(OTHER)
    reopened = SkillTasks(TaskStore(manager.store.path), AsyncMock())
    reopened.start()
    try:
        ((owner, row),) = reopened.store.schedules()
        assert owner == AGENT.id
        assert row["state"] == "paused"
        assert not reopened.store.entries(OTHER.id)
        assert not reopened.store.entries(CONVERSATION)
        reopened.reader.assert_not_awaited()
    finally:
        await reopened.stop()


async def test_migrate_unowned_jobs_to_conversation_without_changing_snapshot(engine):
    manager = engine.skill_tasks
    await manager.commit(await propose(engine))
    await manager.stop()
    before = manager.store.entries()
    with closing(sqlite3.connect(manager.store.path)) as db, db:
        db.execute("ALTER TABLE jobs DROP COLUMN profile_id")
    save_settings({desktop_profiles.SETTING: AGENT.id})
    for _ in range(2):
        reopened = TaskStore(manager.store.path)
        assert reopened.entries(CONVERSATION) == before
        assert not reopened.entries(AGENT.id)
    manager.start()
    check = await manager.commit(local(before[0], "run_now"))
    assert check["success"]
    assert manager.reader.await_args.args[1][desktop_profiles.SETTING] == CONVERSATION
