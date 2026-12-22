"""A requested check answers its own conversation without waiting for another user turn."""

import asyncio
import json
import re
from unittest.mock import AsyncMock

import pytest
from PySide6.QtWidgets import QLabel, QMessageBox, QPlainTextEdit
from roomkit.providers.ai import AIResponse, AIToolCall
from scenarios.test_job_watch import PAGE, POSTING, REQUEST, URL
from test_engine_text import SETTINGS, TestProvider
from test_engine_text import setup_text as setup_text
from vc_harness import until

from roomkit_assistant.agent_profiles import CONVERSATION, AgentLibrary, AgentProfile
from roomkit_assistant.desktop_profiles import SETTING
from roomkit_assistant.engine import Engine
from roomkit_assistant.settings import save_settings
from roomkit_assistant.skill_tasks.jobs import Criteria
from roomkit_assistant.skill_tasks.service import available
from roomkit_assistant.skill_tasks.sources import Scan, Source
from roomkit_assistant.skill_tasks.store import TaskStore
from roomkit_assistant.skill_tasks.tools import definition
from roomkit_assistant.toolset import ToolSet
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.main_window import MainWindow

pytestmark = pytest.mark.skipif(not available(), reason="Requires scheduled skills")


class JobProvider(TestProvider):
    def __init__(self):
        super().__init__()
        self.inputs = []

    async def generate(self, context):
        self.contexts.append(context)
        last = str(context.messages[-1].content)
        self.inputs.append(last)
        if len(self.contexts) == 1:
            return self.request("create", REQUEST)
        if "action=history" in last:
            key = re.search(r"automation_id=([0-9a-f]+)", last)[1]
            return self.request("results", {"action": "history", "automation_id": key})
        if URL in last:
            return AIResponse(content=f"Clear Coast · {URL}")
        return AIResponse(content="Acknowledged.")

    @staticmethod
    def request(key, arguments):
        return AIResponse(
            content="",
            tool_calls=[AIToolCall(id=key, name="manage_automations", arguments=arguments)],
        )


@pytest.mark.parametrize("outcome", ["matches", "custom", "empty", "failed", "closed"])
async def test_first_check_replies_only_to_the_requesting_chat(
    outcome, qtbot, setup_text, monkeypatch, tmp_path
):
    config = {"enabled_skills": '["job-watch"]'}
    if outcome == "custom":
        agent = AgentProfile(
            id="a" * 32,
            name="Careers",
            tools=(
                "manage_automations",
                "skill:job-watch",
                "web_search",
                "web_fetch",
                "show_card",
            ),
        )
        config["agent_profiles"] = AgentLibrary(
            profiles=(*AgentLibrary().profiles, agent)
        ).model_dump_json()
        config[SETTING] = agent.id
    settings = SETTINGS | config
    save_settings(config)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    provider = JobProvider()
    engine = setup_text(provider, window._engine)
    if outcome == "custom":
        monkeypatch.setattr(
            engine, "_load_conversation_tools", Engine._load_conversation_tools.__get__(engine)
        )
    else:
        spec = definition(settings, frozenset())
        monkeypatch.setattr(
            engine,
            "_load_conversation_tools",
            AsyncMock(return_value=(ToolSet([spec], [], []), None)),
        )
    release = asyncio.Event()

    async def read(rule, _settings):
        await release.wait()
        if outcome == "failed":
            raise OSError("offline")
        if outcome == "empty":
            return Scan()
        assert isinstance(rule, Criteria)
        match = rule.read(json.dumps(POSTING), URL, PAGE)
        return Scan(
            [match, match],
            [
                Source(site="careers.example", status="matched", url=URL),
                Source(site="careers.example", status="unavailable", url=URL + "/failed"),
            ],
        )

    service = window.skill_tasks
    service.store = TaskStore(tmp_path / "jobs.db")
    service.reader = AsyncMock(side_effect=read)
    service.start()
    replies = []
    engine.text_followup.connect(lambda *args: replies.append(args))
    try:
        await engine.start(settings, text="Find new jobs daily.", conversation_id="thread")
        box = window.findChild(QMessageBox)
        service.reader.assert_not_called()
        next(b for b in box.buttons() if b.text() == "Start search").click()
        await until(lambda: bool(replies))
        assert "approved" in provider.inputs[-1]
        (indicator,) = window._chat._checks
        assert indicator.text() == "Checking now"
        qtbot.waitUntil(lambda: indicator._phase != 0, timeout=1000)
        assert indicator._timer.isActive()
        card = window.assistant_mode.snapshots._views["skill_task"]
        assert not card.checking.isHidden()
        if outcome == "closed":
            await engine.stop()
        release.set()
        await until(lambda: bool(service.store.entries()[0].get("history")))
        service.reader.assert_awaited_once()
        if outcome == "closed":
            assert len(replies) == 1
            assert service.store.messages(service.store.entries()[0]["automation_id"])
            return
        await until(lambda: len(replies) == 2)
        assert not window._chat._checks and card.checking.isHidden()
        if outcome == "failed":
            assert "failed check" in provider.inputs[-1]
            assert URL not in str(provider.contexts[-1].messages)
            return
        assert not engine._services.search_reports
        if outcome == "empty":
            assert "No initial matches" in provider.inputs[-2]
            assert URL not in provider.inputs[-1]
            return
        assert replies[-1] == ("thread", f"Clear Coast · {URL}")
        prompt = provider.inputs[-2]
        assert "action=history" in prompt
        assert URL not in prompt and "Clear Coast" not in prompt
        assert URL + "/failed" in provider.inputs[-1]
        assert provider.inputs[-1].count("Clear Coast") == 1
        key = service.store.entries()[0]["automation_id"]
        assert service.store.owner(key) == config.get(SETTING, CONVERSATION)
        window._automations.open_rules("skill_task", watch_id=key)
        row = window._automations._skill_rows[key]
        owner = "Careers" if outcome == "custom" else "Conversation"
        assert any(owner in label.text() for label in row.findChildren(QLabel))
        next(b for b in row.findChildren(KeyboardButton) if b.text() == "Sources (2)").click()
        sources = row.findChild(QPlainTextEdit)
        assert not sources.isHidden() and sources.isReadOnly()
        assert URL + "/failed" in sources.toPlainText() and "unavailable" in sources.toPlainText()
    finally:
        release.set()
        await window.shutdown()
