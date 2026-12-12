"""Automation edits and Integrations share the same settings."""

import json

import pytest

from roomkit_assistant import network_events, scheduled_events
from roomkit_assistant.automations import DEVICE, DOWNLOAD, FOLDER, TIMER, rules
from roomkit_assistant.event_sources import configured_sources
from roomkit_assistant.settings import load_setting, save_settings
from roomkit_assistant.widgets.automations import Automations
from roomkit_assistant.widgets.buttons import KeyboardButton
from roomkit_assistant.widgets.conversation_home import ConversationSurface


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
    edited.save(remove=True)
    assert json.loads(load_setting("event_schedules")) == [other.reminder]
