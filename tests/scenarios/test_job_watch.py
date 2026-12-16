"""Real scheduling and local review with two skills and fictional job postings."""

import json
import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.skill_manager import build_registry
from roomkit_assistant.skill_tasks import tools, web
from roomkit_assistant.skill_tasks.jobs import Criteria
from roomkit_assistant.skill_tasks.model import criteria
from roomkit_assistant.skill_tasks.sources import Scan
from roomkit_assistant.widgets.main_window import MainWindow

from . import wait_for_checks

TURNS = [
    "J'aimerais recevoir les nouvelles offres d'emploi chaque matin. Demande-moi mes critères.",
    "Poste de Data Engineer en télétravail depuis le Portugal, Python obligatoire. "
    "Tous niveaux et employeurs. Choisis les sites. Chaque matin à 8 h, heure de Tokyo. C'est "
    "mon fuseau de livraison. Uniquement les nouvelles offres et seulement s'il y en a.",
]
SCHEDULE = {"cron": "0 8 * * *", "timezone": "Asia/Tokyo"}
REQUEST = {
    "action": "create",
    "title": "Data engineering",
    "skill": "job-watch",
    "schedule": SCHEDULE,
    "criteria": {
        "role": "Data Engineer",
        "location": "Portugal",
        "work_mode": "remote",
        "requirements": ["Python"],
        "query": "Data Engineer Python remote Portugal",
        "sites": ["careers.example"],
    },
}
PAGE = (
    "Data Engineer at Clear Coast. Remote within Portugal. Python required. EUR 60 000 per year."
)
POSTING = {
    "title": "Data Engineer",
    "employer": "Clear Coast",
    "location": "Portugal",
    "work_mode": "remote",
    "mode_quote": "Remote within Portugal",
    "requirement_quotes": ["Python required"],
    "pay": "EUR 60 000 per year",
}
URL = "https://careers.example/jobs/472"


@pytest.mark.parametrize(
    "wrong",
    [
        {"location": "Japan"},
        {"employer": "Invented"},
        {"work_mode": "hybrid"},
        {"mode_quote": ""},
        {"requirement_quotes": []},
        {"requirement_quotes": ["Data Engineer"]},
    ],
)
def test_require_explicit_eligibility_and_verifiable_evidence(wrong):
    search = Criteria.model_validate(REQUEST["criteria"])
    page = PAGE.replace("Portugal", wrong.get("location", "Portugal"))
    ad = POSTING | {"mode_quote": page.split(". ")[1]} | wrong
    assert search.read(json.dumps(ad), URL, page) is None


def test_unverified_pay_is_omitted_and_location_can_be_in_another_language():
    rule = Criteria.model_validate(REQUEST["criteria"] | {"location": "Sao Paulo"})
    payload = POSTING | dict(
        location="São Paulo", mode_quote="Remote within São Paulo", pay="USD 90000"
    )
    match = rule.read(json.dumps(payload), URL, PAGE.replace("Portugal", "São Paulo"))
    assert match and not match.pay and "São Paulo" in match.label


async def test_daily_jobs(qtbot, tmp_path):
    pytest.importorskip("roomkit_tools.automations")
    skills = ["rental-watch", "job-watch"]
    sources = [{"type": "local", "path": str(Path(__file__).parents[2] / "skills")}]
    registry = build_registry(sources, skills)
    save_settings({"enabled_skills": json.dumps(skills), "skill_sources": json.dumps(sources)})
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    engine = window._engine
    engine._room_id = "trial"
    engine._set_state(EngineState.ACTIVE)
    service = window.skill_tasks
    service.store.path = tmp_path / "searches.db"
    service.reader = AsyncMock(return_value=Scan())
    notifications = []
    window.event_sources.notification.connect(lambda *args: notifications.append(args))
    service.start()
    pending = []
    engine.card_requested.connect(pending.append)

    class Adapter:
        definition = tools.definition(load_settings(), frozenset())

        async def handler(self, name, arguments):
            return await engine._handle_tool_call(name, arguments)

    adapter = Adapter()
    try:
        port = os.getenv("ROOMKIT_JOB_PORT")
        if port:
            from .search_model import local_model, propose

            await propose(
                port,
                os.environ["ROOMKIT_JOB_MODEL"],
                registry,
                adapter,
                pending,
                "job-watch",
                "Asia/Tokyo",
                TURNS,
            )
        else:
            await adapter.handler("manage_automations", REQUEST)
        (card,) = pending
        rule = criteria(card.rule)
        assert isinstance(rule, Criteria)
        assert rule.work_mode == "remote" and rule.location.casefold() == "portugal"
        assert "python" in str(rule.requirements).lower()
        assert 1 <= len(rule.sites) <= 3
        assert card.rule["schedule"] == SCHEDULE
        assert not service.store.entries()
        service.reader.assert_not_called()
        view = window.assistant_mode.snapshots._views["skill_task"]
        assert "Portugal" in view.dialog.text() and "Asia/Tokyo" in view.dialog.text()
        assert all(site in view.dialog.informativeText() for site in rule.sites)
        next(b for b in view.dialog.buttons() if b.text() == "Start search").click()
        await wait_for_checks(service, 1)
        assert not notifications
        if port:
            async with local_model(port, os.environ["ROOMKIT_JOB_MODEL"]) as provider:
                match = await web.extract(provider, rule, URL, PAGE)
                assert (
                    await web.extract(provider, rule, URL, PAGE.replace("Portugal", "Japan"))
                    is None
                )
        else:
            match = rule.read(json.dumps(POSTING), URL, PAGE)
        assert match is not None
        service.reader.return_value = Scan([match, match])
        for attempt in (2, 3):
            await adapter.handler(
                "manage_automations", {"action": "run_now", "automation_id": card.key}
            )
            next(b for b in view.dialog.buttons() if b.text() == "Check now").click()
            await wait_for_checks(service, attempt)
        assert len(notifications) == 1
        inbox = window._agent_activity.inbox
        text = inbox.items.item(0).text()
        assert "Clear Coast" in text and URL in text
        history = json.loads(
            await adapter.handler(
                "manage_automations", {"action": "history", "automation_id": card.key}
            )
        )
        saved = history["automations"][0]
        assert saved["skill"] == "job-watch"
        matches = saved["history"][1]["listings"]
        assert len(matches) == 1 and matches[0]["url"] == URL
        assert "Clear Coast" in matches[0]["employer"]
    finally:
        await service.stop()
        engine._set_state(EngineState.IDLE)
        window.assistant_mode.snapshots.clear()
