"""Shared profile library and the independent outgoing call selection."""

import json

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QInputDialog, QMessageBox

from roomkit_assistant.agent_profiles import CONVERSATION, AgentLibrary
from roomkit_assistant.phone_profiles import load_profiles, selected_profile
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.widgets.settings.panel import SettingsPanel


def legacy():
    return {
        "phone_instructions": "Introduce yourself.",
        "phone_profile": "Réception",
        "phone_profiles": json.dumps(
            [
                {
                    "name": "Réception",
                    "instructions": "Ask who is calling.",
                    "provider": "openai",
                    "model": "previous-model",
                    "voice": "previous-voice",
                },
                {"name": "Matcha", "instructions": "Confirm the booking."},
            ]
        ),
    }


def test_upgrade_preserves_call_selection_and_never_reimports_a_deleted_profile():
    old = legacy()
    save_settings({**old, "system_prompt": "Private prompt", "phone_host": "line.test"})
    saved = load_settings()
    raw = saved["agent_profiles"]
    assert "Private prompt" not in raw and "line.test" not in raw
    assert saved["phone_profile_id"] not in ("", CONVERSATION, "Réception")
    assert selected_profile(saved) == selected_profile(old)
    assert load_profiles(saved) == load_profiles(old)
    assert load_profiles(saved)[CONVERSATION].instructions == "Introduce yourself."
    assert selected_profile(saved).apply({"phone_host": "other.test"}) == {
        "phone_host": "other.test",
        "conversation_mode": "realtime",
        "provider": "openai",
        "openai_model": "previous-model",
        "openai_voice": "previous-voice",
    }
    assert not any(QSettings().contains(f"room/{k}") for k in old)
    assert load_settings()["agent_profiles"] == raw
    save_settings({"agent_profiles": AgentLibrary().model_dump_json(), **old})
    assert list(load_profiles(load_settings())) == [CONVERSATION]
    with pytest.raises(ValueError, match="Choose a valid agent"):
        selected_profile(load_settings())


@pytest.mark.parametrize(
    "bad",
    [
        "{",
        '[{"name":"Wrong","phone_host":"replacement"}]',
        '[{"name":"Wrong","provider":"other"}]',
        '[{"name":"Matcha"},{"name":"matcha"}]',
    ],
)
def test_bad_legacy_data_is_preserved_without_silent_fallback(qtbot, bad):
    save_settings({**legacy(), "phone_profiles": bad})
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    page = panel.page("agent_profiles")
    assert page.problem.text() and not page.get_settings()
    assert not panel.page("integrations").communications.calls.profiles.choice.isEnabled()
    panel.reject()
    assert QSettings().value("room/phone_profiles") == bad
    assert not QSettings().contains("room/agent_profiles")
    with pytest.raises(ValueError):
        selected_profile(load_settings())


def test_reject_invalid_library_records_and_cross_channel_overrides():
    save_settings(legacy())
    raw = json.loads(load_settings()["agent_profiles"])
    builtin, custom, other = raw["profiles"]
    for rows in [
        [custom],
        [builtin, {**custom, "id": "unknown"}],
        [builtin, custom, {**other, "id": custom["id"]}],
        [builtin, {**custom, "revision": 0}],
        [builtin, {**custom, "phone_enabled": True}],
        [builtin, {**custom, "openai_api_key": "secret"}],
    ]:
        with pytest.raises(ValueError, match="Could not read Agent profiles"):
            AgentLibrary.read(json.dumps({**raw, "profiles": rows}))


@pytest.mark.parametrize("first", ["integrations", "agent_profiles"])
def test_library_and_picker_keep_pending_edits_and_selection_across_navigation(qtbot, first):
    save_settings(legacy())
    original = load_settings()
    key = original["phone_profile_id"]
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.resize(820, 620)
    panel.show()
    panel._navigate(first)
    if first == "integrations":
        phone = panel.page("integrations").communications.calls
        phone.duration.setValue(83)
        phone.profiles.manage.click()
    assert panel._current_page_key == "agent_profiles"
    page = panel.page("agent_profiles")
    page.catalog.search.setText("reception")
    assert page.catalog.rows[2].isHidden()
    page.catalog.rows[1].manage.click()
    editor = page.editor
    assert editor.model.currentText() == "previous-model"
    assert editor.voice.currentData() == "previous-voice"
    editor.name.setText("Matcha")
    assert editor.name_warning.text()
    assert page.profiles[key].name == "Réception"
    editor.name.setText("Reception Desk")
    editor.instructions.setPlainText("Offer to take a message.")
    page.back.click()
    page.calls.click()
    assert panel._current_page_key == "integrations"
    assert panel.page("integrations").tabs.bar.currentIndex() == 6
    phone = panel.page("integrations").communications.calls
    if first == "integrations":
        assert phone.duration.value() == 83
    assert phone.profiles.choice.currentData() == key
    assert phone.profiles.choice.currentText() == "Reception Desk"
    assert not phone.enabled.isChecked()
    phone.profiles.manage.click()
    assert not page.catalog.search.text()
    assert page.catalog.rows[1].title.text() == "Reception Desk"
    assert load_settings()["agent_profiles"] == original["agent_profiles"]
    panel.reject()
    saved = load_settings()
    assert saved["phone_profile_id"] == key
    assert selected_profile(saved).instructions == "Offer to take a message."
    assert AgentLibrary.read(saved["agent_profiles"]).by_id()[key].revision == 2
    assert not saved["phone_enabled"]


def test_editing_and_assigning_a_copy_are_independent_and_lazy(qtbot, monkeypatch):
    save_settings(legacy())
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    page = panel.page("agent_profiles")
    page.catalog.rows[1].manage.click()
    original = load_settings()["phone_profile_id"]
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ("New agent", True))
    page.duplicate.click()
    assert page.editor.instructions.toPlainText() == "Ask who is calling."
    assert page.editor.model.currentText() == "previous-model"
    assert page.make_default.isEnabled()
    page.editor.instructions.setPlainText("Ask for a preferred time.")
    page.make_default.click()
    assert "integrations" not in panel._page_widgets
    assert not page.make_default.isEnabled()
    panel.reject()
    saved = load_settings()
    assert saved["phone_profile_id"] != original
    assert selected_profile(saved).name == "New agent"
    assert load_profiles(saved)[original].instructions == "Ask who is calling."
    assert not QSettings().contains("room/phone_enabled")


def test_unknown_default_requires_explicit_replacement(qtbot):
    save_settings({**legacy(), "phone_profile": "Missing"})
    with pytest.raises(ValueError):
        selected_profile(load_settings())
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    picker = panel.page("integrations").communications.calls.profiles
    assert picker.choice.currentIndex() == -1 and picker.warning.text()
    picker.choice.setCurrentIndex(2)
    panel.reject()
    assert selected_profile(load_settings()).name == "Matcha"


def test_search_and_removal_do_not_reassign_an_agent(qtbot, monkeypatch):
    save_settings(legacy())
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel._search.setText("profils agents")
    QTest.keyClick(panel._search, Qt.Key_Return)
    assert panel._current_page_key == "agent_profiles"
    page = panel.page("agent_profiles")
    assert page.catalog.rows[0].remove_button.isHidden()
    assert not page.catalog.rows[1].remove_button.isEnabled()
    page.catalog.search.setText("Matcha")
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    page.catalog.rows[2].remove_button.click()
    panel.reject()
    assert selected_profile(load_settings()).name == "Réception"
    assert len(load_profiles(load_settings())) == 2
