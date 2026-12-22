"""Tool selection changes a single profile draft, without broadening global grants."""

import json

import pytest
from PySide6.QtCore import Qt

from roomkit_assistant import desktop_profiles, tool_catalog
from roomkit_assistant.agent_profiles import AgentLibrary, AgentProfile
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.widgets.settings.agent_tool_choices import QUICK_ADD
from roomkit_assistant.widgets.settings.agent_tools import AgentTools
from roomkit_assistant.widgets.settings.panel import SettingsPanel


@pytest.fixture
def picker(qtbot):
    tools = AgentTools({})
    qtbot.addWidget(tools)
    return tools


def test_category_add_remove_and_multi_step_undo_are_single_edits(picker):
    picker.select(("web_search", "read"))
    changes = []
    picker.changed.connect(lambda: changes.append(picker.values()))
    picker.categories.setCurrentItem(picker._items["Files"])
    assert picker._items["Files"].text(1) == "1/7"
    assert len(picker.toggles) == 7
    assert picker.add.toolTip().splitlines() == ["List folders", "Read PDFs"]
    assert picker.remove.toolTip() == "Read files"
    picker.add.click()
    expected = ("list", "pdf_read", "read", "web_search")
    assert changes == [expected]
    assert picker._items["Files"].text(1) == "3/7"
    assert not picker.add.isEnabled()
    picker.remove.click()
    assert picker.values() == ("web_search",)
    picker.undo.click()
    assert picker.values() == expected
    picker.undo.click()
    assert picker.values() == ("read", "web_search")
    assert len(changes) == 4
    assert not picker.undo.isEnabled()


def test_search_across_categories_and_scope_actions_to_results(picker):
    picker.select(("read", "timer_start", "get_route"))
    picker.categories.setCurrentItem(picker._items["Files"])
    picker.search.setText("agenda")
    assert set(picker.toggles) == {"get_agenda", "get_reminders"}
    picker.search.setText("WEB")
    assert set(picker.toggles) == {"web_search", "web_fetch"}
    picker._sections["Web"].action.click()
    assert set(picker.values()) == {"read", "timer_start", "get_route", "web_search", "web_fetch"}
    picker.search.setText("web_fetch")
    picker._sections["Web"].action.click()
    assert picker.values() == ("get_route", "read", "timer_start", "web_search")
    picker.search.setText("no matching tool")
    assert not picker.add.isEnabled() and not picker.remove.isEnabled()
    picker.search.setText("timer")
    picker.remove.click()
    assert picker.values() == ("get_route", "read", "web_search")


def test_selected_filter_tracks_changes_and_undo_is_per_profile(picker):
    picker.select(("camera_capture", "telephony_call"))
    picker.filters.setCurrentIndex(1)
    assert set(picker.toggles) == {"camera_capture", "telephony_call"}
    picker.toggles["camera_capture"].click()
    assert set(picker.toggles) == {"telephony_call"}
    picker.undo.click()
    assert picker.toggles["camera_capture"].isChecked()
    picker.remove.click()
    assert not picker.toggles and picker.values() == ()
    picker.select(("get_weather",))
    picker.undo.click()
    assert not picker.undo.isEnabled()
    assert picker.values() == ("get_weather",)
    assert set(picker.toggles) == {t.name for t in tool_catalog.CATALOG}


@pytest.mark.parametrize("shortcut", QUICK_ADD)
def test_shortcut_is_additive_and_skips_disabled_tools(picker, shortcut):
    keys = QUICK_ADD[shortcut]
    assert set(keys) <= {tool.name for tool in tool_catalog.CATALOG}
    picker.refresh({"disabled_tools": json.dumps(keys[:1])})
    picker.select(("generate_image",))
    picker.search.setText("weather")
    picker.shortcuts[shortcut].click()
    assert set(picker.values()) == {"generate_image", *keys[1:]}
    assert set(picker.toggles) == set(picker.values())
    assert not picker.shortcuts[shortcut].isEnabled()
    picker.undo.click()
    assert picker.values() == ("generate_image",)


def test_bulk_add_leaves_individual_and_external_tools_untouched(picker, tmp_path):
    settings = {
        "enabled_skills": '["watch"]',
        "cli_tools": '[{"id":"local","name":"Local","command":"tool"}]',
        "mcp_servers": '[{"id":"hidden-id","name":"Café","url":"https://example.org"}]',
        "acp_projects": json.dumps([{"name": "Demo", "agent": "codex", "folder": str(tmp_path)}]),
    }
    picker.refresh(settings)
    external = {entry.key for entry in desktop_profiles.integrations(settings)}
    assert len(external) == 4
    picker.add.click()
    assert "web_search" in picker.values()
    assert not set(picker.values()) & (
        external
        | set(tool_catalog.PHONE_TOOLS)
        | {"trash", "move", "copy", "clipboard_read", "screen_capture", "camera_capture"}
    )
    picker.search.setText("hidden-id")
    assert not picker.toggles
    picker.search.setText("cafe")
    assert not picker.add.isEnabled()
    picker.toggles["mcp:hidden-id"].click()
    assert "mcp:hidden-id" in picker.values()
    picker.undo.click()
    assert "mcp:hidden-id" not in picker.values()


def test_unavailable_grants_are_revocable_and_refresh_invalidates_undo(picker):
    picker.select(("web_search", "mcp:private-ref", "get_weather"))
    picker.refresh({"disabled_tools": '["web_search", "web_fetch"]'})
    picker.filters.setCurrentIndex(2)
    assert {"web_search", "web_fetch", "mcp:private-ref"} <= picker.toggles.keys()
    assert "private-ref" not in picker.toggles["mcp:private-ref"].accessibleName()
    assert not picker.toggles["web_fetch"].isEnabled()
    assert not picker.add.isEnabled()
    picker.remove.click()
    assert picker.values() == ("get_weather",)
    assert not picker.toggles["web_search"].isEnabled()
    assert "mcp:private-ref" not in picker.toggles
    picker.undo.click()
    assert picker.toggles["mcp:private-ref"].isChecked()
    picker.toggles["web_search"].click()
    picker.refresh({})
    assert not picker.undo.isEnabled()
    assert picker.values() == ("get_weather", "mcp:private-ref")


def test_editor_drafts_return_from_integrations_and_save_only_profile_grants(qtbot):
    agent = AgentProfile(id="1" * 32, name="Matcha", instructions="Private")
    other = AgentProfile(id="2" * 32, name="Other", tools=("clipboard_read",))
    library = AgentLibrary(profiles=(*AgentLibrary().profiles, agent, other))
    save_settings({"agent_profiles": library.model_dump_json()})
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel._navigate("agent_profiles")
    page = panel.page("agent_profiles")
    page.catalog.rows[1].manage.click()
    page.editor.tabs.bar.setCurrentIndex(1)
    picker = page.editor.tools
    picker.shortcuts["Web research"].click()
    assert page.profiles[agent.id].tools == ("web_fetch", "web_search")
    picker.configure.click()
    integrations = panel.page("tools_skills")
    assert integrations.tabs.bar.currentIndex() == 1
    integrations.tools.toggles["web_fetch"].setChecked(False)
    panel._sidebar.select_page("agent_profiles")
    assert page.editor.tabs.bar.currentIndex() == 1
    assert picker.toggles["web_fetch"].isChecked()
    picker.toggles["web_fetch"].click()
    assert "web_fetch" not in picker.toggles
    assert AgentLibrary.read(load_settings()["agent_profiles"]) == library
    panel.accept()
    saved = load_settings()
    profiles = AgentLibrary.read(saved["agent_profiles"]).by_id()
    assert profiles[agent.id].tools == ("web_search",)
    assert profiles[agent.id].instructions == "Private"
    assert profiles[other.id] == other
    assert "web_fetch" in tool_catalog.disabled_tools(saved)


@pytest.mark.parametrize(("width", "height"), [(820, 620), (1060, 820)])
def test_native_picker_fits_settings_and_accepts_keyboard_navigation(qtbot, width, height):
    agent = AgentProfile(id="1" * 32, name="Matcha")
    library = AgentLibrary(profiles=(*AgentLibrary().profiles, agent))
    long_name = "guide-" + "x" * 180
    save_settings(
        {
            "agent_profiles": library.model_dump_json(),
            "enabled_skills": json.dumps([long_name]),
        }
    )
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.setAttribute(Qt.WA_DontShowOnScreen)
    panel.resize(width, height)
    panel.show()
    panel._navigate("agent_profiles")
    page = panel.page("agent_profiles")
    page.catalog.rows[1].manage.click()
    page.editor.tabs.bar.setCurrentIndex(1)
    picker = page.editor.tools
    qtbot.waitUntil(picker.isVisible)
    bar = page.editor.tabs.bar
    if width == 1060:
        font = bar.font()
        font.setPixelSize(20)
        bar.setFont(font)
    qtbot.waitUntil(
        lambda: all(bar.height() >= bar.tabRect(i).height() for i in range(bar.count()))
    )
    assert picker.filters.elideMode() == Qt.ElideNone
    qtbot.keyClick(picker.categories, Qt.Key_Down)
    assert picker._group() == "Information"
    assert len(picker.toggles) == 4
    qtbot.keyClick(picker.toggles["get_current_date"], Qt.Key_Space)
    assert picker.values() == ("get_current_date",)
    picker.search.setText("guide-")
    skill = picker.toggles[f"skill:{long_name}"]
    qtbot.waitUntil(lambda: skill.isVisible() and skill.width() > 0)
    assert skill.accessibleName() == long_name
    assert not panel._scrolls["agent_profiles"].horizontalScrollBar().maximum()
    assert not picker.listing.horizontalScrollBar().maximum()


def test_configure_follows_single_matching_category(picker):
    picker.refresh({"mcp_servers": '[{"id":"notes","name":"Obsidian","command":"demo"}]'})
    destinations = []
    picker.configure_requested.connect(destinations.append)
    for query in ("Obsidian", "telephony_call", "web_fetch"):
        picker.search.setText(query)
        picker.configure.click()
    assert destinations == [
        "tools_skills:mcp",
        "integrations:communications",
        "tools_skills:tools",
    ]
