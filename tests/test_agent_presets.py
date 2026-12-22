"""Templates and saved tool sets create independent, reviewed profile grants."""

import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from roomkit_assistant.agent_presets import BUILTIN_SETS, SETTING, TEMPLATES, ToolSets
from roomkit_assistant.agent_profiles import CONVERSATION, AgentLibrary, AgentProfile
from roomkit_assistant.constants import ATTITUDE_PRESETS
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.tool_catalog import CATALOG
from roomkit_assistant.widgets.settings.agent_presets import NewProfileDialog, ToolSetsDialog
from roomkit_assistant.widgets.settings.panel import SettingsPanel

FIRST = AgentProfile(id="a" * 32, name="Matcha", tools=("read", "camera_capture", "web_search"))
OTHER = AgentProfile(id="b" * 32, name="Other", tools=("get_weather",))
PROFILES = AgentLibrary(profiles=(*AgentLibrary().profiles, FIRST, OTHER))
SAVED = ToolSets(sets={"Shared": ("camera_capture", "read", "web_fetch", "mcp:gone")})


def workspace(qtbot, **settings):
    save_settings({"agent_profiles": PROFILES.model_dump_json(), **settings})
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel._navigate("agent_profiles")
    return panel, panel.page("agent_profiles")


def new_dialog(page, library=SAVED):
    return NewProfileDialog(page, page.editor.tools.choices(), library, page._unique)


def test_starter_catalogues_reference_existing_tools_and_personalities():
    assert {"web_search", "web_fetch", "manage_automations"} <= set(BUILTIN_SETS["Monitoring"])
    known = {entry.name for entry in CATALOG}
    assert len({item.name for item in TEMPLATES}) == len(TEMPLATES)
    for template in TEMPLATES:
        assert not template.personality or template.personality in dict(ATTITUDE_PRESETS)
        assert set(template.tools) <= known
    for keys in BUILTIN_SETS.values():
        assert keys and set(keys) <= known
        assert len(set(keys)) == len(keys)


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.name)
def test_preview_creates_an_unassigned_editable_agent(qtbot, monkeypatch, template):
    panel, page = workspace(qtbot, disabled_tools='["web_fetch"]')

    def choose(dialog):
        assert not dialog.create_button.isEnabled()
        dialog.name.setText("  mATcha ")
        assert not dialog.create_button.isEnabled()
        dialog.name.setText("Pilot")
        dialog.template.setCurrentText(template.name)
        assert dialog.create_button.isEnabled()
        assert dialog.values()["tools"] == dialog.review.selection()
        dialog.create_button.click()
        return dialog.result()

    monkeypatch.setattr(NewProfileDialog, "exec", choose)
    page.catalog.add_button.click()
    agent = page.profiles[page._active]
    assert agent.instructions == template.instructions
    assert agent.personality == template.personality
    assert agent.whatsapp_instructions == template.whatsapp_instructions
    assert agent.call_instructions == template.call_instructions
    assert not agent.whatsapp_call_text
    assert agent.name == "Pilot"
    assert set(agent.tools) <= set(template.tools)
    assert not set(agent.tools) & {"web_fetch", "telephony_call", "start_conversation_task"}
    assert page._default == page._chat == CONVERSATION
    assert len(AgentLibrary.read(load_settings()["agent_profiles"]).profiles) == 3
    page.editor.prompt.setPlainText("Updated")
    panel.accept()
    saved = load_settings()
    assert AgentLibrary.read(saved["agent_profiles"]).by_id()[agent.id].instructions == "Updated"
    assert not saved["phone_enabled"] and not saved["whatsapp_enabled"]


def test_extra_set_keeps_explicit_choices_and_excludes_missing_entries(qtbot):
    _, page = workspace(qtbot, disabled_tools='["web_fetch"]')
    dialog = new_dialog(page)
    dialog.template.setCurrentText("Research assistant")
    dialog.review.rows["read"].toggle.click()
    dialog.extra.setCurrentIndex(1)
    rows = dialog.review.rows
    assert not rows["read"].toggle.isChecked()
    assert not rows["web_fetch"].toggle.isEnabled()
    assert not rows["mcp:gone"].toggle.isEnabled()
    assert not rows["camera_capture"].toggle.isChecked()
    rows["camera_capture"].toggle.click()
    assert "camera_capture" in dialog.values()["tools"]
    dialog.extra.setCurrentIndex(0)
    assert "camera_capture" not in dialog.values()["tools"]
    dialog.template.setCurrentText("Blank")
    assert dialog.values()["tools"] == ()


def test_saving_applying_and_undoing_are_isolated(qtbot, monkeypatch):
    panel, page = workspace(qtbot)
    tools = page.editor.tools
    page.catalog.rows[1].manage.click()

    def save(dialog):
        dialog.tabs.bar.setCurrentIndex(1)
        dialog.name.setText("Daily tools")
        dialog.snapshot.rows["read"].toggle.click()
        dialog.submit.click()
        return dialog.result()

    monkeypatch.setattr(ToolSetsDialog, "exec", save)
    tools.sets_button.click()
    assert page.tool_sets.sets == {"Daily tools": ("camera_capture", "web_search")}
    assert page.profiles[FIRST.id] == FIRST
    assert load_settings()[SETTING] == ""
    page.back.click()
    page.catalog.rows[2].manage.click()

    def use(dialog):
        assert dialog.choice.currentData() == "Daily tools"
        assert dialog.review.selection() == ("web_search",)
        dialog.submit.click()
        return dialog.result()

    monkeypatch.setattr(ToolSetsDialog, "exec", use)
    tools.sets_button.click()
    assert page.profiles[OTHER.id].tools == ("get_weather", "web_search")
    tools.undo.click()
    assert page.profiles[OTHER.id] == OTHER
    panel.accept()
    saved = load_settings()
    assert ToolSets.read(saved[SETTING]) == page.tool_sets
    assert AgentLibrary.read(saved["agent_profiles"]) == PROFILES


def test_review_integration_id_only_and_explicit_grants(qtbot):
    cli = {"id": "alpha", "name": "Example", "command": "private-binary"}
    _, page = workspace(qtbot, cli_tools=json.dumps([cli]))
    dialog = new_dialog(page)
    dialog.template.setCurrentText("Developer")
    assert not dialog.review.rows["cli:alpha"].toggle.isChecked()
    dialog.review.rows["cli:alpha"].toggle.click()
    keys = dialog.values()["tools"]
    assert "cli:alpha" in keys
    sets = ToolSets(sets={"Development": keys})
    assert "private-binary" not in sets.model_dump_json()
    review = ToolSetsDialog(page, page.editor.tools.choices(), ("read",), sets)
    assert not review.review.rows["read"].toggle.isEnabled()
    assert "cli:alpha" not in review.review.selection()
    review.choice.setCurrentIndex(review.choice.findText("Built-in · Development"))
    assert not review.review.rows["cli:alpha"].toggle.isChecked()
    assert not review.delete.isVisibleTo(review)


def test_update_rename_delete_and_cancel_do_not_change_profile(qtbot, monkeypatch):
    panel, page = workspace(qtbot, agent_tool_sets=SAVED.model_dump_json())
    page.catalog.rows[1].manage.click()
    tools = page.editor.tools

    def update(dialog):
        dialog.tabs.bar.setCurrentIndex(1)
        dialog.name.setText("sharED")
        assert not dialog.submit.isEnabled()
        dialog.target.setCurrentIndex(1)
        dialog.name.setText("Replacement")
        dialog.submit.click()
        return dialog.result()

    monkeypatch.setattr(ToolSetsDialog, "exec", update)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Cancel)
    tools.sets_button.click()
    assert page.tool_sets == SAVED
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    tools.sets_button.click()
    assert page.tool_sets.sets == {"Replacement": tuple(sorted(FIRST.tools))}

    def remove(dialog):
        dialog.delete.click()
        return dialog.result()

    monkeypatch.setattr(ToolSetsDialog, "exec", remove)
    tools.sets_button.click()
    assert page.tool_sets == ToolSets()
    assert page.profiles[FIRST.id] == FIRST
    panel.accept()
    assert ToolSets.read(load_settings()[SETTING]) == ToolSets()


@pytest.mark.parametrize(
    "raw",
    [
        "{",
        "{}",
        '{"version":2,"sets":{}}',
        '{"version":1,"sets":{"x":["read"],"X":["list"]}}',
        '{"version":1,"sets":{"x":[{"token":"secret"}]}}',
    ],
)
def test_invalid_saved_sets_preserved_independently(qtbot, raw):
    panel, page = workspace(qtbot, agent_tool_sets=raw)
    assert page.tool_sets is None
    dialog = ToolSetsDialog(page, page.editor.tools.choices(), (), page.tool_sets)
    assert not dialog.tabs.bar.isTabEnabled(1)
    assert dialog.review.selection() == ("web_fetch", "web_search")
    assert SETTING not in page.get_settings()
    panel.accept()
    assert load_settings()[SETTING] == raw


def test_set_tabs_fit_styled_tab_rects(qtbot):
    panel, page = workspace(qtbot)
    panel.setAttribute(Qt.WA_DontShowOnScreen)
    panel.resize(1000, 780)
    panel.show()
    sets = ToolSetsDialog(page, page.editor.tools.choices(), FIRST.tools, SAVED)
    sets.setAttribute(Qt.WA_DontShowOnScreen)
    sets.show()
    bar = sets.tabs.bar
    for index in range(bar.count()):
        bar.setCurrentIndex(index)
        qtbot.waitUntil(lambda index=index: bar.height() >= bar.tabRect(index).height())
        assert bar.tabRect(index).height() >= bar.fontMetrics().height() + 2
