"""Event Sources settings are independent of model tool permissions."""

import pytest
import shiboken6

from roomkit_assistant import desktop_events
from roomkit_assistant.conversations import Conversation, ConversationStore
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.widgets.settings.event_sources_page import EventSourcesPage


@pytest.fixture
def page(qapp):
    page = EventSourcesPage(load_settings())
    yield page
    shiboken6.delete(page)


def test_desktop_events_start_off(page):
    saved = page.get_settings()
    assert saved[desktop_events.DOWNLOADS_SETTING] is False
    assert saved[desktop_events.DOWNLOADS_FOLDER_SETTING] == ""
    assert saved[desktop_events.FOLDER_SETTING] == ""


def test_desktop_events_turned_on_are_kept_after_a_save_and_reload(
    qapp, page, monkeypatch, tmp_path
):
    page.downloads_events.setChecked(True)
    folders = iter([str(tmp_path / "Inbox"), str(tmp_path / "Events")])
    monkeypatch.setattr(
        "roomkit_assistant.widgets.settings.event_sources_page.QFileDialog.getExistingDirectory",
        lambda *args, **kwargs: next(folders),
    )
    page.change_downloads.click()
    page.events_folder_button.click()

    save_settings(page.get_settings())
    reloaded = EventSourcesPage(load_settings())

    try:
        assert reloaded.downloads_events.isChecked()
        assert reloaded.get_settings()[desktop_events.DOWNLOADS_FOLDER_SETTING] == str(
            tmp_path / "Inbox"
        )
        assert reloaded.get_settings()[desktop_events.FOLDER_SETTING] == str(tmp_path / "Events")
        reloaded.events_folder_button.click()  # Remove
        assert reloaded.get_settings()[desktop_events.FOLDER_SETTING] == ""
    finally:
        shiboken6.delete(reloaded)


def test_rule_survives_rename_and_missing_room_never_selects_another(qtbot):
    store = ConversationStore()
    one = Conversation(
        id="one", title="Home", entries=[{"kind": "message", "role": "user", "text": "Hi"}]
    )
    two = Conversation(id="two", title="Other", entries=one.entries)
    store.save(one)
    store.save(two)
    page = EventSourcesPage(load_settings())
    qtbot.addWidget(page)
    page.downloads_events.setChecked(True)
    page.pdf_only.setChecked(True)
    delivery = page.downloads
    delivery.mode.setCurrentIndex(delivery.mode.findData("save_notify"))
    assert not delivery.warning.isHidden()
    delivery.room.setCurrentIndex(delivery.room.findData("one"))
    assert delivery.warning.isHidden()
    page.set_memory(False)
    assert not delivery.warning.isHidden()
    save_settings(page.get_settings())
    one.rename("House")
    store.save(one)
    reloaded = EventSourcesPage(load_settings())
    qtbot.addWidget(reloaded)
    assert reloaded.downloads.room.currentText() == "House"
    assert reloaded.pdf_only.isChecked()
    missing = EventSourcesPage({**load_settings(), "desktop_events_downloads_room": "gone"})
    qtbot.addWidget(missing)
    assert not missing.downloads.warning.isHidden()
    assert missing.get_settings()["desktop_events_downloads_room"] == "gone"


def test_missing_native_schedule_keeps_the_settings_without_running_them(qtbot, monkeypatch):
    from roomkit_assistant import scheduled_events as scheduled
    from roomkit_assistant.event_sources import configured_sources

    monkeypatch.setattr(scheduled, "_schedule", None)
    raw = '[{"id":"one","when":{"cron":"0 8 * * *","timezone":"UTC"},"mode":"notify"}]'
    save_settings({scheduled.SETTING: raw})
    page = EventSourcesPage(load_settings())
    qtbot.addWidget(page)
    assert not page.schedules.add.isEnabled()
    assert page.get_settings()[scheduled.SETTING] == raw
    assert not configured_sources()


def test_add_preview_reload_and_remove_reminders(qtbot, monkeypatch):
    import json
    from datetime import UTC, datetime

    from roomkit_assistant import scheduled_events as scheduled

    class Preview:
        def __init__(self, **options):
            self.options = options

        def next_after(self, after):
            if self.options.get("cron") == "bad":
                return None
            return datetime.now(UTC).isoformat()

    if not scheduled.available():
        monkeypatch.setattr(scheduled, "_schedule", Preview)
        monkeypatch.setattr(scheduled, "_stream", object())

    page = EventSourcesPage(load_settings())
    qtbot.addWidget(page)
    page.schedules.add.click()
    first = page.schedules.editors[0]
    assert first.delivery.mode.currentData() == "notify"
    assert first.delivery.mode.findData("live") == -1
    first.name.setText("Inbox")
    first.kind.setCurrentIndex(first.kind.findData("cron"))
    first.zone.setText("America/Toronto")
    first.cron.setText("bad")
    assert "Paused" in first.preview.text()
    first.cron.setText("0 8 * * 1-5")
    assert "Next reminder" in first.preview.text()
    page.schedules.add.click()
    second = page.schedules.editors[1]
    second.kind.setCurrentIndex(second.kind.findData("interval_seconds"))
    second.minutes.setValue(90)
    saved = page.get_settings()
    one, two = json.loads(saved[scheduled.SETTING])
    assert one["when"] == {"cron": "0 8 * * 1-5", "timezone": "America/Toronto"}
    assert one["id"] != two["id"]
    assert two["when"]["interval_seconds"] == 5400
    save_settings(saved)
    reloaded = EventSourcesPage(load_settings())
    qtbot.addWidget(reloaded)
    assert reloaded.get_settings()[scheduled.SETTING] == saved[scheduled.SETTING]
    reloaded.schedules.editors[0].remove.click()
    assert json.loads(reloaded.get_settings()[scheduled.SETTING]) == [two]


def test_new_devices_start_off_and_never_offer_voice(qtbot, monkeypatch):
    from roomkit_assistant import network_events as network

    monkeypatch.setattr(network, "_stream", object())
    page = EventSourcesPage(load_settings())
    qtbot.addWidget(page)
    assert not page.devices.isChecked()
    assert not page.include_returns.isChecked() and not page.include_returns.isEnabled()
    assert not page.network.share_model.isChecked()
    assert page.network.mode.findData("live") < 0
    assert not page.network.isEnabled()
    page.devices.click()
    assert page.include_returns.isEnabled()
    assert page.network.isEnabled()
    assert page.get_settings()["network_events_mode"] == "notify"
    page.network.mode.setCurrentIndex(page.network.mode.findData("save"))
    page.set_memory(False)
    assert not page.network.warning.isHidden()


def test_departure_delay_round_trip_is_independent_of_return_alerts(qtbot, monkeypatch):
    from roomkit_assistant import network_events as network
    from roomkit_assistant.event_sources import configured_sources

    monkeypatch.setattr(network, "_stream", object())
    page = EventSourcesPage(load_settings())
    qtbot.addWidget(page)
    delay = page.departure_delay
    assert not delay.isEnabled()
    assert delay.currentData() == 60_000
    assert [delay.itemData(i) for i in range(delay.count())] == [10_000, 60_000, 300_000]
    page.devices.click()
    assert delay.isEnabled() and not page.include_returns.isChecked()
    delay.setCurrentIndex(delay.findData(10_000))
    page.devices.click()
    assert not delay.isEnabled()
    save_settings(page.get_settings())
    reloaded = EventSourcesPage(load_settings())
    qtbot.addWidget(reloaded)
    assert reloaded.departure_delay.currentData() == 10_000
    reloaded.devices.click()
    reloaded.include_returns.click()
    save_settings(reloaded.get_settings())
    (rule,) = configured_sources()
    assert rule.open_source == network.DeviceWatch(include_returns=True, grace_period_ms=10_000)


@pytest.mark.parametrize(
    ("stored", "effective"), [("300000", 300_000), ("bad", 60_000), (1, 60_000), (None, 60_000)]
)
def test_departure_delay_uses_same_fallback_in_ui_and_source(
    qtbot, monkeypatch, stored, effective
):
    from roomkit_assistant import network_events as network
    from roomkit_assistant.event_sources import configured_sources

    monkeypatch.setattr(network, "_stream", object())
    settings = load_settings()
    settings.update({network.SETTING: True, network.GRACE_SETTING: stored})
    page = EventSourcesPage(settings)
    qtbot.addWidget(page)
    assert page.departure_delay.currentData() == effective
    (rule,) = configured_sources(settings.get)
    assert rule.open_source == network.DeviceWatch(grace_period_ms=effective)


def test_task_round_trip_and_switching_back_to_silent_delivery(qtbot, tmp_path):
    from roomkit_assistant.automations import rules
    from roomkit_assistant.event_sources import NEW_ROOM, configured_sources

    save_settings(
        {"desktop_events_downloads": True, "desktop_events_downloads_folder": str(tmp_path)}
    )
    page = EventSourcesPage(load_settings())
    qtbot.addWidget(page)
    action = page.downloads
    action.mode.setCurrentIndex(action.mode.findData("task"))
    assert action.room.currentData() == NEW_ROOM
    assert action.warning.text()
    save_settings(page.get_settings())
    assert not configured_sources()
    action.instruction.setPlainText("  Help with this download.  ")
    action.read_file.setChecked(True)
    assert not action.warning.text()
    save_settings(page.get_settings())
    (rule,) = rules()
    assert rule.instruction == "Help with this download." and rule.room == NEW_ROOM
    assert rule.read_file and "New conversation" in rule.summary({})[1]
    reloaded = EventSourcesPage(load_settings())
    qtbot.addWidget(reloaded)
    again = reloaded.downloads
    assert again.instruction.toPlainText() == rule.instruction and again.read_file.isChecked()
    again.mode.setCurrentIndex(again.mode.findData("save"))
    assert again.room.findData(NEW_ROOM) < 0
    assert not again.room.currentData() and again.warning.text()
    save_settings(reloaded.get_settings())
    assert not configured_sources()
    assert not rules()[0].instruction and not rules()[0].read_file


def test_scheduled_task_survives_both_editors_and_stays_tool_free(qtbot, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from roomkit_assistant import scheduled_events as scheduled
    from roomkit_assistant.automations import TIMER, rules
    from roomkit_assistant.event_sources import ANNOUNCE_ROOM, NEW_ROOM, configured_sources
    from roomkit_assistant.widgets.automations import RuleForm

    monkeypatch.setattr(scheduled, "available", lambda: True)
    monkeypatch.setattr(scheduled, "upcoming", lambda when: datetime.now(UTC) + timedelta(days=1))
    form = RuleForm(None, [TIMER], {})
    qtbot.addWidget(form)
    delivery = form.delivery
    delivery.mode.setCurrentIndex(delivery.mode.findData("task"))
    delivery.instruction.setPlainText("Prepare my agenda.")
    assert delivery.read_file.isHidden()
    form.result().save()
    page = EventSourcesPage(load_settings())
    qtbot.addWidget(page)
    reminder = page.schedules.editors[0].delivery
    assert reminder.room.currentData() == NEW_ROOM
    assert reminder.format_choice.currentData() == NEW_ROOM
    reminder.format_choice.setCurrentIndex(reminder.format_choice.findData(ANNOUNCE_ROOM))
    assert reminder.instruction.toPlainText() == "Prepare my agenda."
    reminder.instruction.setPlainText("Plan tomorrow.")
    save_settings(page.get_settings())
    (rule,) = rules()
    assert rule.instruction == "Plan tomorrow." and rule.mode == "task"
    (source,) = configured_sources()
    assert source.audio == ANNOUNCE_ROOM and rule.room == ANNOUNCE_ROOM
    assert source.instruction == rule.instruction and not source.read_file
    save_settings({"conversation_memory": False})
    assert not configured_sources()
