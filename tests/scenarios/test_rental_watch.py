"""Replay real Assistant approvals, scheduling, filtering and inbox with fictional web data."""

import json
import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QMessageBox

from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.skill_manager import build_registry
from roomkit_assistant.skill_tasks import tools
from roomkit_assistant.skill_tasks.model import TaskReview, criteria
from roomkit_assistant.skill_tasks.rentals import Listing
from roomkit_assistant.skill_tasks.service import local_change
from roomkit_assistant.skill_tasks.sources import Scan
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.main_window import MainWindow

from . import wait_for_checks

TURNS = [
    "Demande-moi la zone, le budget charges comprises et mes critères. Chaque matin, "
    "envoie-moi les liens et les prix des nouvelles annonces de location qui correspondent. "
    "Envoie-moi un message uniquement s’il y a un résultat.",
    "levis, quebec, budget 2800 dollars, 5 et demi plus, animaux, non meublé",
    "Tous les matins à 8 h, heure de Lévis. En dollars canadiens, chauffage, électricité, "
    "eau chaude et tous les frais obligatoires compris. Les animaux doivent être acceptés. "
    "Pour la taille, je veux au moins 5,5 pièces. Choisis les mots-clés.",
]


SKILL = "rental-watch"
CREATE = {
    "action": "create",
    "skill": SKILL,
    "title": "Lévis rentals",
    "schedule": {"cron": "0 8 * * *", "timezone": "America/Toronto"},
    "criteria": {
        "city": "Lévis",
        "region": "Québec",
        "minimum_size": 5.5,
        "monthly_limit": 2800,
        "currency": "CAD",
        "pets_required": True,
        "unfurnished_required": True,
        "included_costs": ["heating", "electricity", "hot water"],
        "query": "Lévis apartment rentals 5½ pets allowed",
    },
}


def listing(key, rent, extras=0, **changes):
    ad = dict(
        city="Lévis",
        region="Québec",
        currency="CAD",
        size=5.5,
        pets_allowed=True,
        unfurnished=True,
        rent={"amount": rent, "quote": f"Rent {rent}"},
        extras=[{"amount": extras, "quote": f"Fees {extras}"}] if extras else [],
        coverage_quote="Other utilities included",
        size_quote="5½",
        pets_quote="Pets allowed",
        furnishing_quote="Unfurnished",
    )
    page = (
        f"Lévis, Québec. Rent {rent} CAD. Fees {extras}. Other utilities included. "
        "5½ 6½ Pets allowed. Unfurnished."
    )
    return Listing(**(ad | changes)), f"https://rentals.example/{key}", page


async def test_rental_watch(qtbot, tmp_path, monkeypatch):
    pytest.importorskip("roomkit_tools.automations", reason="Requires scheduled skill support")
    sources = [{"type": "local", "path": str(Path(__file__).parents[2] / "skills")}]
    registry = build_registry(sources, [SKILL])
    assert "manage_automations" in (await registry.load_skill(SKILL)).instructions
    save_settings({"enabled_skills": json.dumps([SKILL]), "skill_sources": json.dumps(sources)})
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    window._header.assistant.click()
    engine = window._engine
    engine._room_id = "trial"
    engine._set_state(EngineState.ACTIVE)
    service = window.skill_tasks
    service.store.path = tmp_path / "rental.db"
    inbox = window._agent_activity.inbox
    notifications = []
    window.event_sources.notification.connect(lambda *args: notifications.append(args))
    baseline = listing("100", 2400)
    first = listing("101", 2550, 100)
    limit = listing("102", 2700, 100, size=6.5, size_quote="6½")
    later = listing("103", 2500)
    excluded = [
        listing("201", 2700, 101),
        listing("202", 2400, coverage_quote="Unknown"),
        listing("203", 2400, city="Québec"),
        listing("204", 2400, size=4.5),
        listing("205", 2400, pets_allowed=False),
        listing("206", 2400, unfurnished=False),
        listing("207", 2400, pets_quote=""),
        listing("208", 2400, furnishing_quote=""),
    ]
    pages = iter(
        [
            [baseline],
            [baseline, first, limit, first, *excluded],
            [listing("101?utm_medium=test", 2450), limit, *excluded],
            [],
            None,
            [first, later, later],
        ]
    )

    async def read(rule, _settings):
        batch = next(pages)
        if batch is None:
            raise OSError("Source unavailable")
        return Scan([m for ad, url, page in batch if (m := ad.match(rule, url, page))])

    service.reader = AsyncMock(side_effect=read)
    service.start()
    pending = []
    engine.card_requested.connect(pending.append)

    class Adapter:
        definition = tools.definition(load_settings(), frozenset())

        async def handler(self, name, arguments):
            return await engine._handle_tool_call(name, arguments)

    adapter = Adapter()
    assert adapter.definition
    try:
        if port := os.getenv("ROOMKIT_RENTAL_PORT"):
            from .search_model import propose

            await propose(
                port,
                os.environ["ROOMKIT_RENTAL_MODEL"],
                registry,
                adapter,
                pending,
                SKILL,
                "America/Toronto",
                TURNS,
            )
        else:
            result = json.loads(await adapter.handler("manage_automations", CREATE))
            assert result["approval_required"]
        (proposal,) = pending
        assert proposal.rule["schedule"] == CREATE["schedule"]
        rule = criteria(proposal.rule)
        assert rule.city == "Lévis" and rule.minimum_size == 5.5 and rule.currency == "CAD"
        assert rule.monthly_limit == 2800 and rule.pets_required and rule.unfurnished_required
        assert len(rule.included_costs) >= 3
        assert not service.store.entries()
        service.reader.assert_not_called()
        card = window.assistant_mode.home.carousel.cards["card:skill_task"]
        qtbot.waitUntil(lambda: card.current)
        card.activated.emit()
        assert "2800" in card.dialog.text()
        assert card.dialog.defaultButton() is card.dialog.button(QMessageBox.Cancel)
        next(b for b in card.dialog.buttons() if b.text() == "Start search").click()
        saved = await wait_for_checks(service, 1)
        assert not notifications
        key = saved["automation_id"]
        (initial,) = service.store.messages(key)[saved["history"][0]["started"]]
        assert initial.url.endswith("/100") and initial.total == 2400
        engine._set_state(EngineState.IDLE)
        for day in range(1, 6):
            if day == 2:
                await service.stop()
                service.start()
            service.commit(TaskReview(key=key, change=local_change(saved, "run_now")))
            saved = await wait_for_checks(service, day + 1)
            print(f"Morning {day} | {saved['history'][-1]['summary']}")
            assert len(notifications) == (1 if day < 5 else 2)
        assert [check["success"] for check in saved["history"]] == [True] * 4 + [False, True]
        assert inbox.items.count() == 2
        assert (
            "2650 CAD" in inbox.items.item(1).text() and "2800 CAD" in inbox.items.item(1).text()
        )
        assert "https://rentals.example/103" in inbox.items.item(0).text()
        alerts = window.assistant_mode.alerts
        assert alerts.card.pages() == 2 and inbox.unread_count == 2
        alerts.card.forward.click()
        alerts.card.click()
        qtbot.waitUntil(inbox.isVisible)
        assert inbox.unread_count == 1
        assert "2650 CAD" in inbox.detail.toPlainText()
        assert "2800 CAD" in inbox.detail.toPlainText()
        assert "2500 CAD" not in inbox.detail.toPlainText()
        opened = []
        monkeypatch.setattr("PySide6.QtGui.QDesktopServices.openUrl", opened.append)
        for link in (
            "file:///private",
            "https://rentals.example/103",
            "https://rentals.example/102",
        ):
            inbox.detail.anchorClicked.emit(QUrl(link))
        assert opened == [QUrl("https://rentals.example/102")]
        window.assistant_mode.escape()
        window.assistant_mode.escape()
        window._automations.open_rules("skill_task", watch_id=key)
        qtbot.waitUntil(window._automations.isVisible)
        row = window._automations._skill_rows[key]
        assert len(row.findChildren(KeyboardButton, "listingLink")) == 4
        engine._set_state(EngineState.ACTIVE)
        response = await adapter.handler("list_notifications", {"unread_only": True})
        unread = json.loads(response)["notifications"]
        assert len(unread) == 1 and unread[0]["matches"][0]["url"].endswith("/103")
        assert "/100" not in response
        save_settings({"enabled_skills": "[]"})
        assert "rentals.example" not in await adapter.handler("list_notifications", {})
        save_settings({"enabled_skills": json.dumps([SKILL])})
        history = json.loads(
            await adapter.handler(
                "manage_automations", {"action": "history", "automation_id": key}
            )
        )
        checks = history["automations"][0]["history"]
        assert [len(check["listings"]) for check in checks] == [1, 2, 0, 0, 0, 1]
        assert checks[-1]["listings"][0]["url"].endswith("/103")
        row.toggle.click()
        assert service.store.entries()[0]["state"] == "paused"
        remove = window._automations._skill_rows[key].remove
        remove.click()
        remove.click()
        assert not service.store.entries() and not service.store.messages(key)
        assert not engine.notifications.recent()
    finally:
        await service.stop()
        engine._set_state(EngineState.IDLE)
        window.assistant_mode.snapshots.clear()
