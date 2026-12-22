"""Run the example MCP server over stdio with an isolated vault and a fake CLI."""

import asyncio
import json
import os
import shlex
import sys
import zipfile
from pathlib import Path

import pytest
from roomkit import ToolFailedError
from roomkit.providers.ai import AIResponse, AIToolCall
from roomkit.providers.ai.mock import MockAIProvider

from roomkit_assistant import desktop_profiles
from roomkit_assistant.agent_profiles import AgentLibrary, AgentProfile, ToolPermissions, ToolRule
from roomkit_assistant.cards.skill_task.view import explain
from roomkit_assistant.mcp_bundle_install import inspect_bundle
from roomkit_assistant.mcp_manager import MCPManager
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.skill_tasks import runner, tools
from roomkit_assistant.skill_tasks.service import SkillTasks
from roomkit_assistant.skill_tasks.store import TaskStore

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SERVER = EXAMPLES / "obsidian-mcp"
SKILL = "rapport-production"
READ = "obsidian_open_tasks"
WRITE = "obsidian_create_report"


def test_obsidian_bundle_import(tmp_path):
    path = tmp_path / "Obsidian.mcpb"
    with zipfile.ZipFile(path, "w") as bundle:
        for name in ("manifest.json", "server.py", "pyproject.toml"):
            bundle.write(SERVER / name, name)
    assert inspect_bundle(path).manifest.fields[0].key == "vault"


@pytest.fixture
def obsidian(tmp_path):
    if os.name != "posix":
        pytest.skip("The CLI stub uses a shell script")
    vault = tmp_path / "Jack - Production"
    vault.mkdir()
    (vault / ".obsidian").mkdir()
    (vault / "Projet.md").write_text("- [ ] Report", encoding="utf-8")
    (tmp_path / "Secret.md").write_text("Private", encoding="utf-8")
    (vault / "Link.md").symlink_to(tmp_path / "Secret.md")
    binary = tmp_path / "obsidian"
    binary.write_text(
        """#!/bin/sh
[ "$1" = "vault=Jack - Production" ] || exit 1
case "$2" in
    vault) pwd -P ;;
    files) printf '%s\\n' Projet.md Link.md ../Secret.md ;;
    tasks) echo '[{"file":"Projet.md","text":"Open task"},{"file":"Link.md","text":"Hidden"}]' ;;
    read) cat Projet.md ;;
    *) exit 1 ;;
esac
""",
        encoding="utf-8",
    )
    binary.chmod(0o755)
    server = {
        "id": "vault",
        "name": "Production",
        "command": shlex.quote(sys.executable),
        "args": shlex.join([str(SERVER / "server.py"), str(vault)]),
        "env": f"PATH={tmp_path}:/usr/bin:/bin",
    }
    return vault, server


async def test_obsidian_rejects_unlisted_notes_links_and_overwrites(obsidian):
    vault, server = obsidian
    mcp = MCPManager([server])
    try:
        await mcp.connect_all()
        assert json.loads(await mcp.handle_tool_call("obsidian_list_notes", {})) == {
            "result": "Projet.md"
        }
        for path in ("Link.md", "../Secret.md"):
            with pytest.raises(ToolFailedError):
                await mcp.handle_tool_call("obsidian_read_note", {"path": path})
        assert "Report" in await mcp.handle_tool_call("obsidian_read_note", {"path": "Projet.md"})
        args = {"day": "2026-12-22", "markdown": "Original"}
        await mcp.handle_tool_call(WRITE, args)
        with pytest.raises(ToolFailedError):
            await mcp.handle_tool_call(WRITE, dict(args, markdown="Replacement"))
        assert (vault / "Rapport 2026-12-22.md").read_text() == "Original\n"
    finally:
        await mcp.close_all()


async def test_scheduled_mcp_uses_reviewed_operations_only(qapp, obsidian, tmp_path, monkeypatch):
    pytest.importorskip("roomkit_tools.automations")
    vault, server = obsidian
    key = "mcp:" + server["id"]
    profile = AgentProfile(
        id="a" * 32,
        name="Jack",
        tools=("manage_automations", "show_card", f"skill:{SKILL}", key),
        permissions=ToolPermissions(
            operations={
                key: {READ: ToolRule(autonomous="allow"), WRITE: ToolRule(autonomous="ask")}
            }
        ),
    )
    save_settings(
        {
            "agent_profiles": AgentLibrary(
                profiles=(*AgentLibrary().profiles, profile)
            ).model_dump_json(),
            "skill_sources": json.dumps(
                [{"type": "local", "path": str(EXAMPLES / "obsidian-skills")}]
            ),
            "enabled_skills": json.dumps([SKILL]),
            "mcp_servers": json.dumps([server]),
        }
    )
    session = desktop_profiles.session_settings(load_settings(), profile, typed=True)
    data = {"day": "2026-12-22", "markdown": "Open task"}
    provider = MockAIProvider(
        ai_responses=[
            AIResponse(content="", tool_calls=[AIToolCall(id="a", name=READ, arguments={})]),
            AIResponse(content="", tool_calls=[AIToolCall(id="b", name=WRITE, arguments=data)]),
            AIResponse(content="Complete"),
        ]
    )
    monkeypatch.setattr(runner, "create_ai_provider", lambda *a, **kw: provider)
    manager = SkillTasks(TaskStore(tmp_path / "schedules.db"))
    manager.start()
    cards, approvals = [], []

    def approve(request):
        approvals.append(request)
        request.answer("ALLOW_ONCE" if request.tool == WRITE else "DENY_ONCE")

    manager.approval_requested.connect(approve)
    try:
        args = dict(
            action="create",
            title="Report",
            skill=SKILL,
            schedule={"cron": "0 8 * * *", "timezone": "America/Toronto"},
            criteria={"task": "Save a report.", "tools": [WRITE]},
        )
        proposal = await tools.call(manager, args, frozenset(), cards.append, session=session)
        assert json.loads(proposal)["approval_required"]
        (card,) = cards
        assert set(card.rule["allowed_tools"]) == {READ, WRITE}
        assert str(vault) not in json.dumps(card.rule)
        review = explain(card)
        assert f"{WRITE} · Production · Ask each time" in review
        assert f"{READ} · Production · Allow" in review
        check = await asyncio.wait_for(manager.commit(card), 20)
        assert check["success"]
        assert {t.name for t in provider.calls[0].tools} - {"read_stored_result"} == {READ, WRITE}
        assert "Open task" in str(provider.calls[1].messages)
        assert "Hidden" not in str(provider.calls[1].messages)
        (request,) = approvals
        assert request.background and json.loads(request.message) == data
        assert (vault / "Rapport 2026-12-22.md").read_text() == "Open task\n"
        save_settings({"mcp_servers": json.dumps([dict(server, args="different")])})
        manager.settings_changed()
        assert manager.store.entries()[0]["state"] == "paused"
    finally:
        await manager.stop()
