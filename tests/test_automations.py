"""Automation edits and Integrations share the same settings."""

import json

import pytest

from roomkit_assistant import network_events, scheduled_events
from roomkit_assistant.automations import DEVICE, DOWNLOAD, FOLDER, TIMER, Rule, rules
from roomkit_assistant.event_sources import NEW_ROOM, configured_sources
from roomkit_assistant.settings import load_setting, load_settings, save_settings
from roomkit_assistant.widgets.automations import Automations
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.conversation_home import ConversationSurface
from roomkit_assistant.widgets.settings.event_sources_page import EventSourcesPage


@pytest.fixture
def panel(qtbot):
    surface = ConversationSurface()
    surface.resize(420, 600)
    qtbot.addWidget(surface)
    panel = Automations(surface, lambda: {"home": "Maison"})
    surface.show()
    panel.open_rules()
    return panel


def choose(combo, value):
    index = combo.findData(value)
    assert index >= 0
    combo.setCurrentIndex(index)


def test_task_preview_only_for_run_a_task(panel):
    save_settings({"text_llm_provider": "chatgpt", "text_chatgpt_model": "chat-model"})
    panel.add_rule.click()
    delivery = panel.form.delivery
    choose(delivery.mode, "task")
    assert "chat-model" in delivery.hint.text()
    assert "new conversation" in delivery.hint.text()
    choose(delivery.room, "home")
    assert "chat-model" in delivery.hint.text() and "recent" in delivery.hint.text()
    choose(delivery.mode, "notify")
    assert "chat-model" not in delivery.hint.text()


def test_folder_validation_cancel_remove_and_missing_destination(panel, tmp_path):
    panel.add_rule.click()
    form = panel.form
    choose(form.when, FOLDER)
    panel.save.click()
    assert panel.warning.text() and not rules()
    form.paths[FOLDER] = str(tmp_path)
    choose(form.delivery.mode, "save")
    panel.save.click()
    assert panel.warning.text() and not rules()
    choose(form.delivery.room, "home")
    panel.save.click()
    (rule,) = rules()
    assert rule.folder == str(tmp_path) and rule.room == "home"
    assert configured_sources()[0].room == "home"
    panel.add_rule.click()
    assert panel.form.when.findData(FOLDER) < 0
    panel.cancel.click()
    panel.open_rules(FOLDER)
    choose(panel.form.delivery.mode, "notify")
    panel.cancel.click()
    assert rules() == [rule]
    remove = panel._scroll.widget().findChild(KeyboardButton, "removeRule")
    remove.click()
    assert rules() == [rule]
    remove.click()
    assert not rules() and not configured_sources()
    panel.open_rules(FOLDER)
    assert panel.form is None and "no longer" in panel.warning.text()


def test_network_requires_explicit_save_and_excludes_live(panel, monkeypatch):
    monkeypatch.setattr(network_events, "_stream", object())
    panel.open_rules(new=True)
    choose(panel.form.delivery.mode, "live")
    choose(panel.form.when, DEVICE)
    assert panel.form.delivery.mode.findData("live") == -1
    assert not load_setting("network_events")
    panel.save.click()
    assert load_setting("network_events")
    assert rules()[0].mode == "activity"
    panel.open_rules(DEVICE)
    choose(panel.form.delivery.mode, "notify")
    panel.save.click()
    assert load_setting("network_events_mode") == "notify"


def test_device_options_round_trip_through_both_editors(panel, qtbot, monkeypatch):
    monkeypatch.setattr(network_events, "_stream", object())
    panel.open_rules(new=True)
    form = panel.form
    assert form.include_returns.isHidden()
    choose(form.when, DEVICE)
    assert form.include_returns.isVisible() and not form.include_returns.isChecked()
    assert not form.delivery.share_model.isVisible()
    form.include_returns.click()
    choose(form.delivery.mode, "task")
    assert form.delivery.share_model.isVisible() and not form.delivery.share_model.isChecked()
    assert "only the alert" in form.delivery.device_hint.text()
    form.delivery.share_model.click()
    assert not form.delivery.share_services.isChecked()
    assert "only announce services" in form.delivery.device_hint.text()
    form.delivery.share_services.click()
    assert "still runs" in form.delivery.device_hint.text()
    form.delivery.instruction.setPlainText("Identify this device")
    panel.save.click()
    (rule,) = rules()
    assert rule.include_returns and rule.share_model and rule.share_services
    assert "returns" in rule.summary({})[0]
    assert "make and model, advertised services" in rule.summary({})[2]
    assert configured_sources()[0].open_source == network_events.DeviceWatch(True, True, True)

    settings = EventSourcesPage(load_settings())
    qtbot.addWidget(settings)
    assert settings.include_returns.isChecked() and settings.network.share_model.isChecked()
    assert settings.network.share_services.isChecked()
    settings.include_returns.click()
    save_settings(settings.get_settings())
    panel.open_rules(DEVICE)
    assert not panel.form.include_returns.isChecked()
    assert panel.form.delivery.share_model.isChecked()
    assert panel.form.delivery.share_services.isChecked()
    choose(panel.form.delivery.mode, "notify")
    panel.save.click()
    assert not rules()[0].share_model and not rules()[0].share_services
    assert configured_sources()[0].open_source == network_events.DeviceWatch()


def test_edit_trigger_keeps_task_until_a_valid_replacement_is_saved(panel, monkeypatch, tmp_path):
    monkeypatch.setattr(network_events, "_stream", object())
    original = Rule(
        DEVICE,
        "task",
        NEW_ROOM,
        instruction="What appeared?",
        include_returns=True,
        share_model=True,
    )
    original.save()
    panel.open_rules()
    panel._scroll.widget().findChild(KeyboardButton, "editRule").click()
    assert panel.form.when.isEnabled() and panel.form.when.currentData() == DEVICE
    choose(panel.form.when, FOLDER)
    panel.save.click()
    assert panel.warning.text() and rules() == [original]
    panel.cancel.click()
    assert rules() == [original]

    panel.open_rules(DEVICE)
    choose(panel.form.when, DOWNLOAD)
    panel.form.paths[DOWNLOAD] = str(tmp_path)
    assert panel.form.delivery.mode.findData("live") >= 0
    assert not panel.form.delivery.read_file.isChecked()
    panel.save.click()
    (moved,) = rules()
    assert moved == Rule(
        DOWNLOAD, "task", NEW_ROOM, str(tmp_path), instruction=original.instruction
    )
    assert not load_setting("network_events_instruction")
    assert not load_setting("network_events_include_returns")
    assert not load_setting("network_events_share_model")
    assert [source.channel for source in configured_sources()] == [DOWNLOAD]


def test_changing_trigger_does_not_overwrite_another_rule(panel, tmp_path):
    download = Rule(DOWNLOAD, "notify", folder=str(tmp_path))
    download.save()
    panel.open_rules(DOWNLOAD)
    choose(panel.form.when, FOLDER)
    panel.form.paths[FOLDER] = str(tmp_path)
    other = Rule(FOLDER, "activity", folder=str(tmp_path))
    other.save()
    panel.save.click()
    assert "already uses" in panel.warning.text()
    assert rules() == [download, other]
    panel.cancel.click()
    panel.open_rules(DOWNLOAD)
    index = panel.form.when.findData(FOLDER)
    assert "already in use" in panel.form.when.itemText(index)
    assert not panel.form.when.model().item(index).isEnabled()


def test_saving_one_trigger_preserves_other_legacy_settings(panel, tmp_path):
    save_settings(
        {"desktop_events_downloads": True, "desktop_events_downloads_folder": str(tmp_path)}
    )
    panel.open_rules(DOWNLOAD)
    assert panel.form.delivery.mode.currentData() == "live"
    panel.form.pdf.setChecked(True)
    panel.save.click()
    assert load_setting("desktop_events_downloads_mode") == "live"
    assert load_setting("desktop_events_downloads_pdf_only")
    assert load_setting("desktop_events_downloads_folder") == str(tmp_path)


def test_closing_an_editor_preserves_the_list_position(panel, monkeypatch, qapp):
    from datetime import UTC, datetime

    monkeypatch.setattr(scheduled_events, "available", lambda: True)
    monkeypatch.setattr(scheduled_events, "upcoming", lambda _: datetime.now(UTC))
    for index in range(10):
        Rule(
            TIMER,
            reminder={
                "id": str(index),
                "label": f"Reminder {index}",
                "mode": "activity",
                "when": {"interval_seconds": 1800, "anchor": "2026-01-01T00:00:00Z"},
            },
        ).save()
    panel.open_rules()
    qapp.processEvents()
    scroll = panel._scroll.verticalScrollBar()
    scroll.setValue(scroll.maximum())
    offset = scroll.value()
    assert offset > 0
    panel._edit_buttons["schedule-9"].click()
    assert panel.form.existing.channel == "schedule-9"
    panel._close.click()
    qapp.processEvents()
    assert panel.form is None and scroll.value() == offset
    assert panel._edit_buttons["schedule-9"].hasFocus()


def test_editing_a_reminder_preserves_id_phase_and_other_rules(panel, monkeypatch):
    from datetime import UTC, datetime

    if not scheduled_events.available():
        monkeypatch.setattr(scheduled_events, "available", lambda: True)
        monkeypatch.setattr(scheduled_events, "upcoming", lambda _: datetime.now(UTC))
    panel.open_rules(new=True)
    choose(panel.form.when, TIMER)
    timing = panel.form.timing
    choose(timing.kind, "interval_seconds")
    timing.minutes.setValue(45)
    timing.name.setText("Check downloads")
    panel.save.click()
    (original,) = rules()
    panel.open_rules(new=True)
    choose(panel.form.when, TIMER)
    panel.form.timing.name.setText("Check mail")
    panel.save.click()
    _, other = rules()
    panel.open_rules(original.channel)
    choose(panel.form.delivery.mode, "save_notify")
    choose(panel.form.delivery.room, "home")
    panel.save.click()
    edited, same = rules()
    assert edited.channel == original.channel
    assert edited.reminder["when"] == original.reminder["when"]
    assert edited.room == "home" and edited.mode == "save_notify"
    assert same == other
    panel.open_rules(edited.channel)
    choose(panel.form.when, FOLDER)
    panel.form.paths[FOLDER] = "/example"
    panel.save.click()
    folder, same = rules()
    assert folder == Rule(FOLDER, "save_notify", "home", "/example")
    assert json.loads(load_setting("event_schedules")) == [other.reminder]
    panel.open_rules(FOLDER)
    choose(panel.form.when, TIMER)
    panel.save.click()
    same, added = rules()
    assert same == other and added.trigger == TIMER and added.channel != original.channel
