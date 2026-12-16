"""Upgrades from the first alert channel layout used by both kinds of schedule."""

import json
import sqlite3
from contextlib import closing
from unittest.mock import Mock

import pytest

from roomkit_assistant.alert_channels import Channels
from roomkit_assistant.follow_ups.store import SQLiteFollowUpStore
from roomkit_assistant.settings import save_settings
from roomkit_assistant.skill_tasks import tools
from roomkit_assistant.skill_tasks.service import SkillTasks
from roomkit_assistant.skill_tasks.store import TaskStore


def legacy_table(path, rows=()):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE alert_channels(source TEXT PRIMARY KEY, desktop INTEGER, "
            "voice INTEGER, whatsapp TEXT)"
        )
        db.executemany("INSERT INTO alert_channels VALUES (?,?,?,?)", rows)


@pytest.mark.parametrize("factory", [SQLiteFollowUpStore, TaskStore])
def test_upgrade_keeps_choices_and_assigns_stable_distinct_revisions(tmp_path, factory):
    path = tmp_path / "alerts.sqlite3"
    legacy_table(path, [("one", 0, 1, "account"), ("two", 1, 0, "")])
    store = factory(path)
    one = store.channels("one")
    two = store.channels("two")
    assert one == Channels(desktop=False, voice=True, whatsapp="account")
    assert two == Channels()
    assert one.revision and two.revision and one.revision != two.revision
    assert factory(path).channels("one").revision == one.revision
    store.edit_channels("one", Channels(), expected=one.revision)
    with pytest.raises(ValueError):
        store.edit_channels("one", one, expected=one.revision)
    assert store.channels("two").revision == two.revision


@pytest.fixture
def manager(tmp_path):
    pytest.importorskip("roomkit_tools.automations")
    save_settings({"enabled_skills": '["morning-briefing"]'})
    path = tmp_path / "tasks.sqlite3"
    legacy_table(path)
    return SkillTasks(TaskStore(path))


async def test_recreate_briefing_after_removal_with_legacy_empty_channels(manager):
    request = dict(
        action="create",
        title="Morning weather",
        skill="morning-briefing",
        schedule={"cron": "30 7 * * *", "timezone": "America/Toronto"},
        criteria={"weather_location": "Toronto"},
    )

    async def approve(args):
        cards = []
        reply = json.loads(await tools.call(manager, args, frozenset(), cards.append))
        assert reply["approval_required"]
        card = cards[0]
        manager.tool().commit(card.change, card.key)
        return card.key

    first = await approve(request)
    await approve({"action": "remove", "automation_id": first})
    second = await approve(request)
    assert first != second
    result = json.loads(await tools.call(manager, {"action": "list"}, frozenset(), None))
    assert [row["automation_id"] for row in result["automations"]] == [second]
    assert result["automations"][0]["alert_channels"] == Channels().label


async def test_storage_failure_does_not_blame_the_schedule_or_leak_details(manager, monkeypatch):
    problem = sqlite3.OperationalError("private path")
    monkeypatch.setattr(manager.store, "entries", Mock(side_effect=problem))
    result = json.loads(await tools.call(manager, {"action": "list"}, frozenset(), None))
    assert "storage" in result["error"]
    assert "cron" not in result["error"] and "private path" not in result["error"]
