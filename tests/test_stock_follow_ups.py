"""Stock monitoring through the local skill, the watch backend and persisted history."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QLineEdit
from vc_harness import until

from roomkit_assistant.cards.follow_up.view import review_text
from roomkit_assistant.follow_ups import reading, stock
from roomkit_assistant.follow_ups.service import FollowUps
from roomkit_assistant.follow_ups.store import SQLiteFollowUpStore
from roomkit_assistant.follow_ups.tools import call, definition
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.tool_catalog import SETTING
from roomkit_assistant.widgets.settings.tools_page import ToolsPage

pytestmark = pytest.mark.skipif(not stock.available(), reason="Requires TwelveDataWatch")


@pytest.fixture
def request_data():
    path = Path(__file__).parents[1] / "skills/stock-watch/SKILL.md"
    return json.loads(path.read_text().split("```json")[1].split("```")[0])


def test_stock_key_and_provider_follow_the_host_settings(qtbot):
    page = ToolsPage(load_settings())
    qtbot.addWidget(page)
    assert page.stocks.provider.currentText() == "Twelve Data"
    assert page.stocks.key.echoMode() == QLineEdit.EchoMode.Password
    page.stocks.key.setText("watch-key")
    page.toggles["manage_watches"].click()
    assert not page.stocks.key.isEnabled() and not page.stocks.provider.isEnabled()
    page.toggles["manage_watches"].click()
    page.stocks.provider.setCurrentIndex(0)
    assert not page.stocks.key.isEnabled()
    save_settings(page.get_settings())
    assert not QSettings().contains("room/twelve_data_api_key")
    saved = load_settings()
    assert saved[stock.KEY] == "watch-key"
    assert stock.blocked(saved)
    assert not stock.blocked({**saved, "stock_provider": stock.PROVIDER})


async def test_stock_example_approval_match_and_recall(tmp_path, request_data, monkeypatch):
    from roomkit_tools import watches

    settings = {stock.KEY: "test-secret", SETTING: json.dumps(["web_fetch", "get_weather"])}
    save_settings(settings)
    spec = definition(settings, frozenset({"web_fetch", "get_weather"}))
    assert spec["parameters"]["properties"]["source"]["enum"] == ["stock"]
    assert "test-secret" not in str(spec)
    read = AsyncMock(side_effect=[None, 205.0, 199.5])
    monkeypatch.setattr(watches.TwelveDataWatch, "read", read)
    generate = Mock(side_effect=AssertionError("A stock watch cannot invoke an LLM"))
    monkeypatch.setattr(reading, "create_ai_provider", generate)
    path = tmp_path / "watch.db"
    service = FollowUps(SQLiteFollowUpStore(path))
    cards = []
    matches = []
    service.matched.connect(matches.append)
    service.start()

    async def invoke(**kwargs):
        result = await call(service, kwargs, frozenset(), cards.append)
        assert "test-secret" not in result
        return json.loads(result)

    try:
        del request_data["every_minutes"]
        assert (await invoke(**request_data))["approval_required"]
        proposal = cards[-1]
        assert "Twelve Data" in review_text(proposal)
        assert proposal.request.every_minutes == 15
        assert not service.store.entries()
        read.assert_not_called()
        service.approve(proposal.request)
        key = proposal.key[:12]
        await until(lambda: service.store.get(proposal.key).checked)
        status = await invoke(action="status", watch_id=key)
        assert status["problem"] == "No recent session quote"
        assert status["value"] is None and status["state"] == "active" and not matches
        read.assert_awaited_once_with("AAPL:NASDAQ", "price", "USD")
        for expected in [205.0, 199.5]:
            assert (await invoke(action="check_now", watch_id=key))["approval_required"]
            assert not matches
            service.change(cards[-1].before, "check_now")
            await until(lambda price=expected: service.store.get(proposal.key).value == price)
        assert len(matches) == 1 and matches[0].reading == "199.5 USD"
        await service.stop()
        save_settings({stock.KEY: ""})
        service = FollowUps(SQLiteFollowUpStore(path))
        service.matched.connect(matches.append)
        service.start()
        watch = (await invoke(action="list"))["watches"][0]
        assert watch["state"] == "matched" and watch["next_check"] is None
        assert watch["condition"] == "< 200 USD" and watch["source"] == "AAPL:NASDAQ · Twelve Data"
        result = await invoke(action="history", watch_id=watch["watch_id"])
        assert len(result["history"]) == 3 and result["value"] == 199.5
        assert len(matches) == 1 and read.await_count == 3
        generate.assert_not_called()
        assert b"test-secret" not in path.read_bytes()
    finally:
        await service.stop()


async def test_unavailable_source_does_not_use_web_or_weather(tmp_path, request_data):
    service = FollowUps(SQLiteFollowUpStore(tmp_path / "db"))
    cards = []
    result = await call(service, request_data, frozenset(), cards.append)
    assert "error" in json.loads(result)
    save_settings({stock.KEY: "local-only"})
    for change in (
        {"resource": "AAPL"},
        {"resource": "ABC:NYSE,XYZ"},
        {"measure": "volume"},
        {"threshold": -1},
        {"reading_unit": "$"},
        {"api_key": "model"},
    ):
        invalid = await call(service, request_data | change, frozenset(), cards.append)
        assert "error" in json.loads(invalid)
    assert not cards and not service.store.entries()


@pytest.mark.parametrize("denied", [True, False])
async def test_access_loss_pauses_the_watch(tmp_path, request_data, denied):
    from roomkit_tools import AccessRefusedError

    save_settings({stock.KEY: "test-key"})
    read = AsyncMock(
        side_effect=AccessRefusedError("denied") if denied else None, return_value=205
    )
    service = FollowUps(SQLiteFollowUpStore(tmp_path / "db"), read)
    service.start()
    cards = []
    try:
        await call(service, request_data, frozenset(), cards.append)
        rule = cards[-1].request
        service.approve(rule)
        if not denied:
            await until(lambda: service.store.get(rule.key).checked)
            save_settings({"stock_provider": ""})
            service.pause_disabled()
        await until(lambda: service.store.get(rule.key).state == "paused")
        paused = service.store.get(rule.key)
        assert paused.due is None and paused.problem
        if denied:
            assert "Twelve Data" in paused.problem
        else:
            with pytest.raises(ValueError, match="Source unavailable"):
                service.change(paused, "resume")
        assert read.await_count == 1
    finally:
        await service.stop()
