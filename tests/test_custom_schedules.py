"""Locally reviewed SKILL.md runs under the originating agent's autonomous grants."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from roomkit.providers.ai import AIResponse, AIToolCall
from roomkit.providers.ai.mock import MockAIProvider
from vc_harness import until

from roomkit_assistant import agent_permissions, desktop_profiles
from roomkit_assistant.agent_profiles import AgentLibrary, AgentProfile, ToolPermissions, ToolRule
from roomkit_assistant.cards.skill_task.view import explain
from roomkit_assistant.engine import Engine
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.file_tools import FileTools
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.skill_tasks import runner, tools
from roomkit_assistant.skill_tasks.model import TaskReview
from roomkit_assistant.skill_tasks.service import SkillTasks, local_change
from roomkit_assistant.skill_tasks.store import TaskStore

SKILL = "production-report"
REQUEST = dict(
    action="create",
    skill=SKILL,
    title="Production",
    schedule={"cron": "0 8 * * *", "timezone": "America/Toronto"},
    criteria={"task": "Résume les blocages de la production."},
)


def save_agent(profile):
    library = AgentLibrary(profiles=(*AgentLibrary().profiles, profile))
    save_settings({"agent_profiles": library.model_dump_json()})
    return desktop_profiles.session_settings(load_settings(), profile, typed=True)


@pytest.fixture
async def setup(tmp_path, qapp, monkeypatch):
    pytest.importorskip("roomkit_tools.automations")
    vault = tmp_path / "Production"
    vault.mkdir()
    (vault / ".obsidian").mkdir()
    note = vault / "Projet.md"
    note.write_text("# Tournage\nLe permis manque. Repère 412.", encoding="utf-8")
    source = tmp_path / "skills" / SKILL
    source.mkdir(parents=True)
    skill = source / "SKILL.md"
    skill.write_text(
        "---\nname: production-report\ndescription: Daily report\nrequires: read\n---\n"
        "Read Projet.md and report the blockers.",
        encoding="utf-8",
    )
    save_settings(
        {
            "enabled_skills": json.dumps([SKILL]),
            "skill_sources": json.dumps([{"type": "local", "path": str(source.parent)}]),
            "file_tool_folders": json.dumps([str(vault)]),
            "disabled_tools": '["web_search","web_fetch"]',
        }
    )
    profile = AgentProfile(
        id="a" * 32,
        name="Jack",
        instructions="Directeur de production",
        tools=("manage_automations", "show_card", f"skill:{SKILL}", "read", "list", "trash"),
        permissions=ToolPermissions(rules={"read": ToolRule(autonomous="allow")}),
    )
    session = save_agent(profile)
    provider = MockAIProvider(
        ai_responses=[
            AIResponse(
                content="",
                tool_calls=[AIToolCall(id="read", name="read", arguments={"path": str(note)})],
            ),
            AIResponse(content="Le permis manque."),
        ]
    )
    monkeypatch.setattr(runner, "create_ai_provider", lambda *a, **kw: provider)
    manager = SkillTasks(TaskStore(tmp_path / "schedules.db"))
    manager.start()
    cards = []

    async def call(**args):
        return json.loads(
            await tools.call(manager, args, frozenset(), cards.append, session=session)
        )

    try:
        yield SimpleNamespace(
            call=call,
            session=session,
            profile=profile,
            manager=manager,
            provider=provider,
            cards=cards,
            vault=vault,
            skill=skill,
            note=note,
        )
    finally:
        await manager.stop()


async def test_custom_run_uses_only_reviewed_files_and_keeps_its_history(setup):
    env = setup
    spec = tools.definition(env.session, frozenset())
    assert spec["parameters"]["properties"]["skill"]["enum"] == [SKILL]
    assert (await env.call(**REQUEST))["approval_required"]
    assert not env.provider.calls and not env.manager.store.entries()
    (card,) = env.cards
    assert card.rule["allowed_tools"] == ["read"]
    assert str(env.vault) in explain(card)
    check = await asyncio.wait_for(env.manager.commit(card), 10)
    assert check["success"], check
    assert {t.name for t in env.provider.calls[0].tools} - {"read_stored_result"} == {"read"}
    assert "Directeur de production" in env.provider.calls[0].system_prompt
    assert "Read Projet.md" in env.provider.calls[0].system_prompt
    assert "412" in str(env.provider.calls[1].messages)
    history = await env.call(action="history", automation_id=card.key)
    assert history["automations"][0]["history"][0]["report"] == "Le permis manque."
    assert "412" not in json.dumps(history)


async def test_agent_can_propose_a_custom_skill_without_web_or_other_skills(setup):
    env = setup
    engine = Engine()
    engine.skill_tasks = env.manager
    engine._session_settings = env.session
    await engine._setup_tools(env.session)
    engine._set_state(EngineState.ACTIVE)
    try:
        assert agent_permissions._scheduled(load_settings(), env.session).state == "Allowed"
        names = {tool["name"] for tool in engine._toolset.all}
        assert "manage_automations" in names and "web_search" not in names
        proposal = json.loads(await engine._dispatch_tool_call("manage_automations", REQUEST))
        assert proposal["approval_required"]
        assert engine._services.task_review.profile_id == env.profile.id
    finally:
        engine._set_state(EngineState.IDLE)


@pytest.mark.parametrize("change", ["skill", "agent", "folder", "autonomy"])
async def test_resources_changed_before_approval_do_not_run(setup, change, tmp_path):
    env = setup
    assert (await env.call(**REQUEST))["approval_required"]
    if change == "skill":
        env.skill.write_text(env.skill.read_text() + "\nChanged.", encoding="utf-8")
    elif change == "agent":
        save_agent(env.profile.model_copy(update={"instructions": "Different role"}))
    elif change == "folder":
        save_settings({"file_tool_folders": json.dumps([str(tmp_path)])})
    else:
        restricted = save_agent(env.profile.model_copy(update={"permissions": ToolPermissions()}))
        assert tools.definition(restricted, frozenset()) is None
        notice = agent_permissions._scheduled(load_settings(), restricted)
        assert notice.state == "Off" and "read" in notice.reason and "Autonomy" in notice.reason
    with pytest.raises(ValueError):
        env.manager.commit(env.cards[0])
    assert not env.provider.calls and not env.manager.store.entries()


async def test_criteria_cannot_select_unavailable_tools_or_supply_host_fields(setup):
    env = setup
    for tool in ("trash", "list", "web_search", "manage_automations", "unknown"):
        criteria = dict(REQUEST["criteria"], tools=[tool])
        assert "error" in await env.call(**dict(REQUEST, criteria=criteria))
    for key in ("skill", "instructions", "revision"):
        criteria = {**REQUEST["criteria"], key: "pretend"}
        assert "error" in await env.call(**dict(REQUEST, criteria=criteria))
    assert not env.cards and not env.provider.calls


@pytest.mark.parametrize("answer", ["ALLOW_ONCE", "DENY_ONCE", "revoke"])
async def test_ask_is_checked_at_dispatch_and_after_approval(setup, answer, monkeypatch):
    env = setup
    assert (await env.call(**REQUEST))["approval_required"]
    ask = ToolPermissions(rules={"read": ToolRule(autonomous="ask")})
    save_agent(env.profile.model_copy(update={"permissions": ask}))
    prompts = []
    reads = []
    original = FileTools.call

    async def record(self, tool, args):
        reads.append(tool)
        return await original(self, tool, args)

    def reply(approval):
        prompts.append(approval)
        if answer == "revoke":
            save_agent(env.profile.model_copy(update={"permissions": ToolPermissions()}))
            approval.answer("ALLOW_ONCE")
        else:
            approval.answer(answer)

    monkeypatch.setattr(FileTools, "call", record)
    env.manager.approval_requested.connect(reply)
    run = env.manager.commit(env.cards[0])
    if answer == "revoke":
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(run, 10)
        assert env.manager.store.entries()[0]["state"] == "paused"
    else:
        result = await asyncio.wait_for(run, 10)
        assert result["success"] == (answer == "ALLOW_ONCE")
    assert reads == (["read"] if answer == "ALLOW_ONCE" else [])
    (prompt,) = prompts
    assert prompt.tool == "read" and prompt.background
    assert json.loads(prompt.message) == {"path": str(env.note)}


async def test_tool_failure_is_not_saved_as_a_successful_model_reply(setup):
    env = setup
    assert (await env.call(**REQUEST))["approval_required"]
    env.note.unlink()
    result = await asyncio.wait_for(env.manager.commit(env.cards[0]), 10)
    assert not result["success"] and "tool failed" in result["summary"]
    assert not env.manager.store.messages(env.cards[0].key)


async def test_restart_and_revocation_protect_report_and_pause_schedule(setup, monkeypatch):
    env = setup
    assert (await env.call(**REQUEST))["approval_required"]
    (card,) = env.cards
    assert (await env.manager.commit(card))["success"]
    await env.manager.stop()
    provider = MockAIProvider(
        ai_responses=[
            AIResponse(
                content="",
                tool_calls=[
                    AIToolCall(id="read2", name="read", arguments={"path": str(env.note)})
                ],
            ),
            AIResponse(content="Toujours en attente."),
        ]
    )
    monkeypatch.setattr(runner, "create_ai_provider", lambda *a, **kw: provider)
    (row,) = env.manager.store.entries()
    overdue = dict(row, next_run="2023-01-01T08:00:00Z")
    assert env.manager.store.replace(row, overdue, profile_id=env.profile.id)
    env.manager.start()
    await until(lambda: len(env.manager.store.entries()[0]["history"]) == 2)
    assert env.manager.store.entries()[0]["next_run"] != overdue["next_run"]
    history = await env.call(action="history", automation_id=card.key)
    assert len(history["automations"][0]["history"]) == 2
    event = env.manager.store.notifications()[0][0]
    assert event.shareable and event.skill_revision
    assert "Toujours en attente" in json.dumps(history, ensure_ascii=False)
    env.skill.write_text(env.skill.read_text() + "\nChanged.", encoding="utf-8")
    env.manager.settings_changed()
    (row,) = env.manager.store.entries()
    assert row["state"] == "paused"
    assert "error" in await env.call(action="history", automation_id=card.key)
    with pytest.raises(ValueError):
        env.manager.commit(TaskReview(key=card.key, change=local_change(row, "resume")))


async def test_instruction_only_skill_does_not_inherit_chat_tools(setup, monkeypatch):
    env = setup
    env.skill.write_text(env.skill.read_text().replace("requires: read\n", ""))
    provider = MockAIProvider(ai_responses=[AIResponse(content="Briefing")])
    monkeypatch.setattr(runner, "create_ai_provider", lambda *a, **kw: provider)
    assert (await env.call(**REQUEST))["approval_required"]
    (card,) = env.cards
    assert card.rule["allowed_tools"] == []
    assert (await asyncio.wait_for(env.manager.commit(card), 10))["success"]
    assert not {t.name for t in provider.calls[0].tools or ()} - {"read_stored_result"}


async def test_mixed_skill_schema_and_follow_ups(setup):
    env = setup
    save_settings(
        {
            "enabled_skills": json.dumps([SKILL, "news-watch", "stock-watch", "price-watch"]),
            "disabled_tools": "[]",
        }
    )
    both = save_agent(
        env.profile.model_copy(
            update={
                "tools": (
                    *env.profile.tools,
                    "skill:news-watch",
                    "skill:stock-watch",
                    "skill:price-watch",
                    "web_fetch",
                    "web_search",
                )
            }
        )
    )
    fields = tools.definition(both, frozenset())["parameters"]["properties"]
    assert fields["skill"]["enum"] == ["news-watch", SKILL]
    assert "sites" in fields
    assert {"task", "tools", "query"} <= fields["criteria"]["properties"].keys()
    assert not fields["criteria"]["required"]
