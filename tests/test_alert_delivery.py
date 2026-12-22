"""Host-only alert choices, with real scheduling, SQLite and Qt but no external sends."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PySide6.QtWidgets import QMessageBox
from vc_harness import until

from roomkit_assistant import alert_delivery, desktop_profiles, phone_tools, whatsapp_chat
from roomkit_assistant.agent_profiles import AgentLibrary, AgentProfile
from roomkit_assistant.alert_channels import Channels
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.follow_ups.store import SQLiteFollowUpStore
from roomkit_assistant.message_backends import WHATSAPP_MESSAGES
from roomkit_assistant.notifications import Notification
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.skill_tasks import briefing
from roomkit_assistant.skill_tasks.model import TaskReview
from roomkit_assistant.skill_tasks.service import available, local_change
from roomkit_assistant.widgets.alert_options import AlertOptions
from roomkit_assistant.widgets.main_window import MainWindow

pytest.importorskip("roomkit_tools.watches")
WATCH = dict(
    action="create",
    title="Ticket price",
    resource="https://example.org/pass",
    measure="Admission",
    reading_unit="EUR",
    threshold=80,
    comparison="below",
)
NUMBER = "15550123456"


@pytest.fixture
def device(monkeypatch):
    result = SimpleNamespace(
        success=True, provider_message_id="ok", metadata={"status": "acknowledged"}
    )
    linked = SimpleNamespace(account=NUMBER, send_text=AsyncMock(return_value=result))
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: linked)
    save_settings({WHATSAPP_MESSAGES: True})
    return linked


@pytest.fixture
async def window(qtbot, monkeypatch, device):
    win = MainWindow()
    qtbot.addWidget(win)
    monkeypatch.setattr(win._engine, "_finalize_event_loop", AsyncMock())
    win.follow_ups._read = AsyncMock(return_value=55.0)
    win.follow_ups.start()
    win.show()
    qtbot.waitExposed(win)
    yield win
    win._engine._set_state(EngineState.IDLE)
    await win.shutdown()


async def preview(window, name="manage_watches", request=None):
    window._engine._set_state(EngineState.ACTIVE)
    result = await window._engine._handle_tool_call(name, request or WATCH)
    assert json.loads(result)["approval_required"]
    box = window.findChild(QMessageBox)
    assert box
    options = box.findChild(AlertOptions)
    assert options and options.desktop.isChecked()
    assert not options.voice.isChecked() and not options.whatsapp.isChecked()
    return box, options


def accept(box):
    next(b for b in box.buttons() if box.buttonRole(b) == QMessageBox.AcceptRole).click()


async def settled(window):
    await until(lambda: bool(window._agent_activity.inbox.notifications()))
    await until(lambda: not window._alerts._sending)
    return window._agent_activity.inbox.notifications()[0]


async def test_local_first_match_only_and_restore(window, device):
    desktop = Mock()
    window.event_sources.notification.connect(desktop)
    box, options = await preview(window)
    options.whatsapp.click()
    options.desktop.click()
    assert "3456" in options.hint.text()
    assert options.hint.height() >= options.hint.heightForWidth(options.hint.width())
    device.send_text.assert_not_awaited()
    accept(box)
    event = await settled(window)
    desktop.assert_not_called()
    device.send_text.assert_awaited_once()
    number, message = device.send_text.await_args.args
    assert number == "+" + NUMBER and "55 EUR" in message and "Ticket price" in message
    assert "Accepted by WhatsApp" in event.delivery
    store = SQLiteFollowUpStore(window.follow_ups.store.path)
    assert store.channels(event.watch_id) == Channels(
        False, False, whatsapp_chat.account_key(device)
    )
    restored, unread = store.notifications()[0]
    assert unread and restored.delivery == event.delivery
    assert NUMBER not in str(restored)
    panel = window._agent_activity.inbox
    assert panel.is_unread(event) and event.delivery in panel.detail.toPlainText()
    from roomkit_assistant.notification_tool import call

    history = window._engine.notifications
    response = call(history, {}, frozenset(), None)
    assert event.delivery in response and NUMBER not in response
    from roomkit_assistant.follow_ups.tools import call as watch

    summary = await watch(window.follow_ups, dict(action="list"), frozenset(), None)
    assert "WhatsApp" in summary and whatsapp_chat.account_key(device) not in summary
    another = type(panel)()
    another.restore(history)
    await asyncio.sleep(0)
    assert another.notifications()[0].delivery == event.delivery
    device.send_text.assert_awaited_once()
    history.change([event], None)
    assert not store.can_send(event.watch_id, event.stamp, store.channels(event.watch_id))
    assert store.replace(store.get(event.watch_id), None)
    assert store.channels(event.watch_id) == Channels()


async def test_edit_alerts_only_applies_to_next_result(window, device):
    window.follow_ups._read.side_effect = [100, 65]
    box, options = await preview(window)
    accept(box)
    service = window.follow_ups
    await until(lambda: service.store.entries()[0].checked)
    first = service.store.entries()[0]
    panel = window._automations
    panel.open_rules()
    row = panel._watch_rows[first.watch_id]
    row.more.click()
    row.alerts.click()
    edit = row.alerts.findChild(QMessageBox)
    opts = edit.findChild(AlertOptions)
    opts.whatsapp.click()
    edit.button(QMessageBox.Save).click()
    assert service.store.entries()[0] == first
    assert "WhatsApp" in row.alerts.text()
    device.send_text.assert_not_awaited()
    row.check.click()
    event = await settled(window)
    assert "Accepted by WhatsApp" in event.delivery
    device.send_text.assert_awaited_once()


@pytest.mark.parametrize("change", ["account", "off", "disabled", "dismiss", "choice"])
async def test_revoked_while_connecting(window, device, change):
    started, resume = asyncio.Event(), asyncio.Event()
    sent = []

    async def send(to, body, *, can_send):
        started.set()
        await resume.wait()
        if can_send():
            sent.append(to)
        return SimpleNamespace(success=False, error="access_ended")

    device.send_text.side_effect = send
    box, options = await preview(window)
    options.whatsapp.click()
    accept(box)
    await asyncio.wait_for(started.wait(), 3)
    event = window._agent_activity.inbox.notifications()[0]
    store = window.follow_ups.store
    if change == "account":
        device.account = "15550009999"
    elif change == "off":
        save_settings({WHATSAPP_MESSAGES: False})
    elif change == "disabled":
        save_settings({"disabled_tools": '["send_message"]'})
    elif change == "dismiss":
        window._agent_activity.inbox.dismiss_all()
    else:
        store.edit_channels(
            event.watch_id, Channels(), expected=store.channels(event.watch_id).revision
        )
    resume.set()
    await until(lambda: not window._alerts._sending)
    assert not sent
    if change == "dismiss":
        assert not store.notifications() and not window._agent_activity.inbox.notifications()
    else:
        assert "skipped" in store.notifications()[0][0].delivery


async def test_new_account_never_inherits_consent(window, device):
    box, options = await preview(window)
    options.whatsapp.click()
    device.account = "15550009999"
    accept(box)
    assert "skipped" in (await settled(window)).delivery
    device.send_text.assert_not_awaited()


async def test_cancel_and_disabled_messaging(window, device):
    save_settings({WHATSAPP_MESSAGES: False})
    box, options = await preview(window)
    assert not options.whatsapp.isEnabled()
    box.button(QMessageBox.Cancel).click()
    await asyncio.sleep(0)
    assert not window.follow_ups.store.entries()
    device.send_text.assert_not_awaited()


@pytest.mark.parametrize("quiet", [True, False])
async def test_system_voice_stays_local_and_respects_quiet_hours(
    window, device, monkeypatch, quiet
):
    speech = Mock()
    speech.enqueue.return_value = 0
    monkeypatch.setattr(alert_delivery, "voice_engine", lambda: "test")
    window._alerts._speech = speech
    save_settings(
        {"event_quiet_enabled": quiet, "event_quiet_start": "10:00", "event_quiet_end": "10:00"}
    )
    box, options = await preview(window)
    options.voice.click()
    accept(box)
    window._engine._set_state(EngineState.IDLE)
    event = await settled(window)
    if quiet:
        assert "Quiet hours" in event.delivery
        speech.enqueue.assert_not_called()
    else:
        speech.enqueue.assert_called_once_with("Ticket price. 55 EUR")
    device.send_text.assert_not_awaited()


@pytest.mark.skipif(not available(), reason="Requires scheduled skills")
async def test_briefing_silent_preview_then_one_self_message(window, device, monkeypatch):
    save_settings({"enabled_skills": '["morning-briefing"]', "calendar_provider": "apple"})
    monkeypatch.setattr(briefing, "_agenda", AsyncMock(return_value="09:00 · Team meeting"))
    service = window.skill_tasks
    service.start()
    box, options = await preview(
        window,
        "manage_automations",
        dict(
            action="create",
            title="My morning",
            skill="morning-briefing",
            criteria={"include_agenda": True},
            schedule={"timezone": "Europe/Lisbon", "cron": "15 7 * * *"},
        ),
    )
    assert "calendar titles" in options.hint.text()
    options.whatsapp.click()
    accept(box)
    await until(lambda: bool(service.store.entries()[0].get("history")))
    assert not service.store.notifications()
    device.send_text.assert_not_awaited()
    row = service.store.entries()[0]
    key = row["automation_id"]
    await service.commit(TaskReview(key=key, change=local_change(row, "run_now")))
    event = await settled(window)
    assert event.briefing and "09:00 · Team meeting" in device.send_text.await_args.args[1]
    assert "Accepted by WhatsApp" in service.store.notifications()[0][0].delivery
    assert "whatsapp" not in json.dumps(service.store.entries())
    assert service.store.replace(service.store.entries()[0], None)
    assert service.store.channels(key) == Channels()
    device.send_text.assert_awaited_once()


@pytest.mark.skipif(not available(), reason="Requires scheduled skills")
async def test_queued_briefing_rechecks_its_agent_before_sending(window, device, monkeypatch):
    agent = AgentProfile(
        id="a" * 32,
        name="Briefings",
        tools=("manage_automations", "show_card", "skill:morning-briefing", "get_weather"),
    )
    library = AgentLibrary(profiles=(*AgentLibrary().profiles, agent))
    save_settings(
        {"enabled_skills": '["morning-briefing"]', "agent_profiles": library.model_dump_json()}
    )
    engine = window._engine
    engine._session_settings = desktop_profiles.session_settings(
        load_settings(), agent, typed=True
    )
    await engine._setup_tools(engine._session_settings)
    monkeypatch.setattr(briefing, "_forecast", AsyncMock(return_value="Lisbon · clear"))
    service = window.skill_tasks
    service.start()
    box, options = await preview(
        window,
        "manage_automations",
        dict(
            action="create",
            title="Forecast",
            skill="morning-briefing",
            criteria={"weather_location": "Lisbon"},
            schedule={"timezone": "Europe/Lisbon", "cron": "15 7 * * *"},
        ),
    )
    options.whatsapp.click()
    accept(box)
    await until(lambda: bool(service.store.entries()[0].get("history")))
    (row,) = service.store.entries()
    # Hold the delivery until the agent is removed. Global weather stays enabled.
    async with window._alerts._slot:
        await service.commit(
            TaskReview(key=row["automation_id"], change=local_change(row, "run_now"))
        )
        assert window._alerts._sending
        save_settings({"agent_profiles": ""})
    event = await settled(window)
    assert event.profile_id == agent.id
    assert "skipped" in service.store.notifications()[0][0].delivery
    device.send_text.assert_not_awaited()


def test_bounded_alert_never_splits_a_url():
    event = Notification(
        "skill_task",
        "Useful",
        "",
        "",
        links=(
            ("First", "https://example.org/1"),
            ("Large", "https://example.org/" + "a" * 4096),
        ),
    )
    text = alert_delivery.whatsapp_text(event)
    assert len(text) <= 4096 and "https://example.org/1" in text
    assert "Large" not in text and "Activity" in text


@pytest.mark.parametrize("reason", ["active", "call"])
async def test_voice_never_interrupts_a_session_or_call(window, device, monkeypatch, reason):
    monkeypatch.setattr(alert_delivery, "voice_engine", lambda: "test")
    window._alerts._speech = speech = Mock()
    box, options = await preview(window)
    options.voice.click()
    if reason == "call":
        window._engine._call_apps = ["Test call"]
    accept(box)
    event = await settled(window)
    assert "Voice skipped" in event.delivery
    speech.enqueue.assert_not_called()
    device.send_text.assert_not_awaited()
    window._engine._call_apps = []


async def test_failed_send_keeps_local_result_and_is_never_retried(window, device, caplog):
    device.send_text.side_effect = TimeoutError("Private connection details")
    box, options = await preview(window)
    options.whatsapp.click()
    accept(box)
    event = await settled(window)
    store = window.follow_ups.store
    assert "unconfirmed" in event.delivery
    assert store.notifications()[0][0].reading == "55 EUR"
    window._alerts.deliver(store, event)
    await asyncio.sleep(0)
    device.send_text.assert_awaited_once()
    assert "Private connection details" not in caplog.text


async def test_stale_settings_and_changed_watch_do_not_inherit_channels(window, device):
    window.follow_ups._read.return_value = 100
    box, options = await preview(window)
    options.whatsapp.click()
    accept(box)
    store = window.follow_ups.store
    await until(lambda: store.entries()[0].checked)
    item = store.entries()[0]
    original = store.channels(item.watch_id)
    assert original.whatsapp
    replacement = item.proposal.model_copy(update={"title": "New watch"})
    assert store.replace(item, item.model_copy(update={"proposal": replacement}))
    assert store.channels(item.watch_id) == Channels()
    with pytest.raises(ValueError):
        store.edit_channels(item.watch_id, original, expected=original.revision)
    device.send_text.assert_not_awaited()


async def test_shutdown_does_not_retry_a_send_on_restore(window, device):
    started = asyncio.Event()

    async def reconnect(*args, **kwargs):
        started.set()
        await asyncio.Future()

    device.send_text.side_effect = reconnect
    box, options = await preview(window)
    options.whatsapp.click()
    accept(box)
    await asyncio.wait_for(started.wait(), 3)
    await window._alerts.stop()
    assert not window._alerts._sending
    saved = window.follow_ups.store.notifications()[0][0]
    assert "unconfirmed" in saved.delivery
    device.send_text.assert_awaited_once()
