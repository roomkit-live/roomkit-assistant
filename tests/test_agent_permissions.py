"""Consent previews use real drafts, synthetic links and no live WhatsApp traffic."""

import pytest
import test_whatsapp_guests
from PySide6.QtCore import Qt
from test_whatsapp_access import GROUP
from test_whatsapp_accounts import DualSource, configure
from test_whatsapp_agents import MATCHA, SECONDARY, library
from test_whatsapp_guests import FIRST, SECOND
from test_whatsapp_owner_chat import opt_in

from roomkit_assistant import agent_permissions as checks
from roomkit_assistant import agent_whatsapp_permissions as wa
from roomkit_assistant import whatsapp_access as access
from roomkit_assistant import whatsapp_calls, whatsapp_permissions
from roomkit_assistant import whatsapp_groups as groups
from roomkit_assistant import whatsapp_guests as guests
from roomkit_assistant.agent_profiles import AgentLibrary, AgentMemory
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.widgets.settings.panel import SettingsPanel

linked = test_whatsapp_guests.linked
READY = {
    "vc_llm_provider": "local",
    "vc_local_model": "offline",
    "vc_local_tools": True,
    "text_llm_provider": "",
    "api_key": "fake",
}
KEY = groups.group_key(GROUP)


class Source(DualSource):
    def __init__(self, *, private_media=False, group_media=False):
        raise AssertionError("Preview started a WhatsApp connection")

    def download_private_media(self):
        raise AssertionError("Preview tried to read private data")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(whatsapp_permissions, "source_type", lambda: Source)
    monkeypatch.setattr(whatsapp_calls, "backend", lambda: object)
    monkeypatch.setattr(checks, "is_available", lambda key: True)


def assign(linked, slot=Slot.SECOND):
    account, personal = configure(linked, slot)
    policy = guests.Guests(
        grant=account.guest_grant,
        approved=(FIRST, SECOND),
        agent_id=MATCHA.id,
        permissions=(
            guests.GuestPermissions(
                guest=SECOND,
                incoming_calls=True,
                call_text="requested",
                web_search=True,
                photos=True,
                agent_id=MATCHA.id,
            ),
        ),
    )
    grant = groups.Grants(
        account=personal.account,
        access_revision=personal.revision,
        profiles={KEY: groups.Profile(agent_id=MATCHA.id, name="Tea", photos=True)},
    )
    save_settings(
        {
            **READY,
            "agent_profiles": library(MATCHA, SECONDARY),
            **slot.store(
                {
                    access.OWNER_CHAT: opt_in(
                        account, agent_id=MATCHA.id, incoming_calls=True, web_search=True
                    ),
                    guests.SETTING: policy.model_dump_json(),
                    groups.SETTING: "{}",
                }
            ),
            **slot.other.store({groups.SETTING: grant.model_dump_json()}),
        }
    )
    return account, policy, grant


def test_local_approval_and_call_modes_are_separate(linked):
    assign(linked)
    settings = load_settings()
    before = settings.copy()
    owner, first, second, new, group = sorted(
        wa.previews(settings, MATCHA), key=lambda p: p.assignment.role == wa.GROUP
    )
    assert settings == before
    assert owner.cells["web_search"].state == owner.cells["call_search"].state == "Allowed"
    assert first.assignment.guest == FIRST and "Default" in first.assignment.label
    assert first.cells["web_search"].target == wa.CHAT
    assert first.cells["incoming_calls"].state == first.cells["call_text"].state == "Off"
    assert second.cells["photos"].state == "Allowed"
    assert second.cells["call_text"].state == "Allowed"
    assert "only when asked" in second.cells["call_text"].reason
    assert new.assignment.guest is None and new.cells["incoming_calls"].state == "Off"
    assert group.assignment.slot == Slot.PRIMARY and group.cells["photos"].state == "Allowed"
    assert "web_search" not in group.cells and "incoming_calls" not in group.cells
    assert all("read" not in p.cells for p in (owner, first, second, group))
    assert wa.previews(settings, SECONDARY) == []
    assert "Private agenda" not in repr(owner)
    assert FIRST.phone not in repr(first) and KEY not in repr(group)


@pytest.mark.parametrize(
    ("overrides", "chat", "call"),
    [
        ({"vc_local_tools": False}, "Off", "Allowed"),
        ({"vc_local_model": ""}, "Off", "Allowed"),
        ({"api_key": ""}, "Allowed", "Off"),
        ({"disabled_tools": '["web_search"]'}, "Off", "Off"),
        ({"web_search_provider": "openai", "openai_api_key": ""}, "Off", "Off"),
        ({"whatsapp_enabled": False}, "Off", "Off"),
    ],
)
def test_text_and_voice_use_their_own_model_and_shared_restrictions(linked, overrides, chat, call):
    assign(linked, Slot.PRIMARY)
    settings = {**load_settings(), **overrides}
    owner = wa.previews(settings, MATCHA)[0]
    assert owner.cells["web_search"].state == chat
    assert owner.cells["call_search"].state == call
    if "whatsapp_enabled" not in overrides:
        for live, state in ((False, chat), (True, call)):
            assert (
                checks.desktop(settings, MATCHA, ["web_search"], live=live)["web_search"].state
                == state
            )


def test_disabled_profile_and_unavailable_integration(linked):
    assign(linked, Slot.PRIMARY)
    settings = load_settings()
    limited = MATCHA.model_copy(
        update={"tools": ("mcp:gone", "read", "get_agenda"), "whatsapp_call_text": False}
    )
    owner = wa.previews(settings, limited)[0]
    assert owner.cells["web_search"].target == "profile:tools"
    assert owner.cells["call_text"].target == "profile:whatsapp"
    desktop = checks.desktop(
        {**settings, "file_tool_folders": "[]", "calendar_provider": ""},
        limited,
        [*limited.tools, "web_search"],
        live=False,
    )
    assert desktop["web_search"].target == "profile:tools"
    assert desktop["mcp:gone"].target == "tools_skills:mcp"
    assert all(p.state == "Off" for k, p in desktop.items() if k in limited.tools)


def test_never_inherit_after_local_override_or_revocation(linked):
    account, policy, grant = assign(linked)
    other = guests.GuestPermissions(guest=FIRST, agent_id="")
    replaced = guests.GuestPermissions(guest=SECOND, agent_id=SECONDARY.id)
    policy = policy.model_copy(update={"permissions": (other, replaced)})
    settings = {**load_settings(), Slot.SECOND.key(guests.SETTING): policy.model_dump_json()}
    assert [p.assignment.guest for p in wa.previews(settings, SECONDARY)] == [SECOND]
    assert not any(p.assignment.guest for p in wa.previews(settings, MATCHA))
    settings[Slot.SECOND.key(access.SETTING)] = access.UNASSIGNED
    assert wa.previews(settings, SECONDARY) == []
    settings[Slot.SECOND.key(groups.SETTING)] = grant.model_dump_json()
    assert all(p.cells["messages"].state == "Off" for p in wa.previews(settings, MATCHA))


def panel_for(qtbot):
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.setAttribute(Qt.WA_DontShowOnScreen)
    panel.resize(820, 620)
    panel.show()
    panel._navigate("agent_profiles")
    page = panel.page("agent_profiles")
    page.catalog.rows[1].manage.click()
    page.editor.tabs.bar.setCurrentIndex(4)
    return panel, page, page.editor.permissions


def test_memory_draft_drives_permissions_and_preserves_account_choice(qtbot, linked):
    assign(linked)
    panel, page, preview = panel_for(qtbot)
    bar = page.editor.tabs.bar
    bar.setCurrentIndex(6)
    memory = page.editor.memory
    assert "is off" in memory.owner.hint.text()
    assert "integrations" not in panel._page_widgets
    limits = AgentMemory(desktop="session", owner="session", guests="off", groups="off")
    for field, mode in limits.model_dump().items():
        choice = getattr(memory, field).choice
        choice.setCurrentIndex(choice.findData(mode))
    bar.setCurrentIndex(4)
    assert page.profiles[MATCHA.id].memory == limits
    assert page.profiles[SECONDARY.id].memory == AgentMemory()
    assert AgentLibrary.read(load_settings()["agent_profiles"]).profiles[1] == MATCHA
    assert AgentLibrary.read(page.get_settings()["agent_profiles"]).profiles[1].memory == limits
    for key, states in (
        ("remember", ["Off", "Off", "Off", "—", "—"]),
        ("recent_context", ["Allowed", "Allowed", "Allowed", "Off", "Off"]),
    ):
        row = list(preview._titles).index(key)
        assert [preview.table.item(row, col).text() for col in range(1, 6)] == states
    preview.table.setCurrentCell(row, 4)
    preview.link.click()
    assert bar.currentIndex() == 6
    memory.desktop.choice.setCurrentIndex(0)
    memory.privacy_requested.emit()
    panel.page("privacy").conversation_memory.setChecked(False)
    panel._sidebar.select_page("agent_profiles")
    assert "Saving is off" in memory.desktop.hint.text()
    assert memory.guests.choice.currentData() == "off"


def test_memory_choices_fit_after_a_change_at_minimum_width(qtbot, linked):
    assign(linked)
    panel, page, _ = panel_for(qtbot)
    page.editor.tabs.bar.setCurrentIndex(6)
    memory = page.editor.memory
    memory.groups.choice.setCurrentIndex(1)
    memory.guests.choice.setCurrentIndex(1)

    def choices_fit():
        assert memory.isVisible()
        for row in (memory.desktop, memory.owner, memory.guests, memory.groups):
            assert row.rect().contains(row.choice.geometry())
        assert not panel._scrolls["agent_profiles"].horizontalScrollBar().maximum()

    qtbot.waitUntil(choices_fit)


@pytest.mark.parametrize("slot", list(Slot))
def test_guest_link_selects_exact_guest_and_reads_pending_changes(qtbot, linked, slot):
    assign(linked, slot)
    panel, page, preview = panel_for(qtbot)
    assert "integrations" not in panel._page_widgets
    assert preview.table.columnCount() == 6
    assert "••••" + FIRST.suffix in preview.pickers[wa.GUEST].currentText()
    preview.pickers[wa.GUEST].setCurrentIndex(1)
    preview.table.setCurrentCell(0, 4)
    assert preview.table.currentItem().text() == "Allowed"
    preview.link.click()
    comm = panel.page("integrations").communications
    assert comm.guests.slot is slot
    assert comm.guests.approved.currentData() == SECOND
    assert comm.views.bar.currentIndex() == 2
    assert comm.guests.permissions.web_search.isChecked()
    comm.guests.permissions.web_search.click()
    panel._sidebar.select_page("agent_profiles")
    assert preview.pickers[wa.GUEST].currentData().guest == SECOND
    assert preview.table.currentItem().text() == "Off" and "this chat" in preview.reason.text()
    assert "guest" in preview.link.text().lower()
    assert page.profiles[MATCHA.id] == MATCHA
    assert (
        next(p for p in wa.previews(load_settings(), MATCHA) if p.assignment.guest == SECOND)
        .cells["web_search"]
        .state
        == "Allowed"
    )
    panel.accept()
    assert (
        next(p for p in wa.previews(load_settings(), MATCHA) if p.assignment.guest == SECOND)
        .cells["web_search"]
        .state
        == "Off"
    )


def test_preview_opens_the_approved_group_without_fetching_or_switching_chats(qtbot, linked):
    assign(linked)
    panel, _, preview = panel_for(qtbot)
    preview.table.setCurrentCell(0, 5)
    assert preview.table.currentItem().text() == "—" and preview.link.isHidden()
    preview.table.setCurrentCell(2, 5)
    preview.link.click()
    comm = panel.page("integrations").communications
    assert comm.groups.slot is Slot.PRIMARY and comm.views.bar.currentIndex() == 1
    linked[Slot.PRIMARY].list_groups.assert_not_called()
    comm.groups._populate({"2" * 64: "Other", KEY: "Tea"})
    assert comm.groups.choice.currentData() == KEY
    assert comm.groups.photos.isChecked()
    assert not comm.groups.agent.choice.currentText().startswith("Missing")


def test_native_permissions_keyboard_and_profile_drafts(qtbot, linked):
    assign(linked)
    panel, page, preview = panel_for(qtbot)
    table = preview.table
    scroll = panel._scrolls["agent_profiles"]
    qtbot.waitUntil(lambda: scroll.verticalScrollBar().value() > 0)
    assert not scroll.horizontalScrollBar().maximum()
    assert not table.horizontalScrollBar().maximum()
    qtbot.keyClick(table, Qt.Key_Right)
    assert table.currentColumn() == 2
    page.editor.tabs.bar.setCurrentIndex(1)
    page.editor.tools.toggles["web_search"].click()
    page.editor.tabs.bar.setCurrentIndex(4)
    table.setCurrentCell(0, 3)
    assert table.currentItem().text() == "Off"
    assert "agent" in preview.reason.text()
    preview.link.click()
    assert page.editor.tabs.bar.currentIndex() == 1
    assert list(page.editor.tools.toggles) == ["web_search"]
    page.editor.tools.undo.click()
    page.editor.tabs.bar.setCurrentIndex(4)
    assert table.currentItem().text() == "Allowed"
    assert page.profiles[MATCHA.id] == MATCHA


def test_private_checks_respect_voice_override_and_media_support(linked, monkeypatch):
    assign(linked, Slot.PRIMARY)
    settings = {
        **load_settings(),
        "conversation_mode": "voice_channel",
        "vc_local_tools": False,
        "text_llm_provider": "local",
        "text_local_tools": True,
    }
    monkeypatch.setattr(whatsapp_permissions, "source_type", lambda: DualSource)
    owner, _, second, *_ = wa.previews(settings, MATCHA)
    assert owner.cells["web_search"].state == owner.cells["call_search"].state == "Allowed"
    assert second.cells["photos"].state == "Off"
    assert second.cells["photos"].target == "models"
    following = MATCHA.model_copy(update={"provider": "", "model": "", "voice": ""})
    owner = wa.previews(settings, following)[0]
    assert owner.cells["web_search"].state == "Allowed"
    assert owner.cells["call_search"].state == owner.cells["call_text"].state == "Off"
    monkeypatch.setattr(whatsapp_calls, "backend", lambda: None)
    owner = wa.previews(settings, MATCHA)[0]
    assert owner.cells["incoming_calls"].target == "models"
    assert owner.cells["call_text"].state == "Off"


def test_profile_and_global_links_do_not_grant_anything(qtbot, linked):
    assign(linked)
    panel, page, preview = panel_for(qtbot)
    page.editor.tabs.bar.setCurrentIndex(3)
    page.editor.call_text.setChecked(False)
    page.editor.tabs.bar.setCurrentIndex(4)
    preview.table.setCurrentCell(6, 3)
    assert preview.table.currentItem().text() == "Off"
    preview.link.click()
    assert page.editor.tabs.bar.currentIndex() == 3 and not page.editor.call_text.isChecked()
    assert load_settings()["agent_profiles"] == library(MATCHA, SECONDARY)
    panel._navigate("integrations:tools")
    tools = panel.page("tools_skills").tools
    tools.toggles["web_search"].setChecked(False)
    panel._sidebar.select_page("agent_profiles")
    page.editor.tabs.bar.setCurrentIndex(4)
    for col in (1, 2, 3):
        assert preview.table.item(0, col).text() == "Off"
    preview.table.setCurrentCell(0, 3)
    preview.link.click()
    assert panel.page("tools_skills").tabs.bar.currentIndex() == 1
    assert not tools.toggles["web_search"].isChecked()
    assert "web_search" in page.profiles[MATCHA.id].tools


def test_no_assignments_and_builtin_keep_the_preview_desktop_only(qtbot, monkeypatch):
    save_settings({**READY, "agent_profiles": library(MATCHA)})
    monkeypatch.setattr(Slot, "device", lambda _: pytest.fail("Inspected WhatsApp device"))
    panel, page, preview = panel_for(qtbot)
    assert preview.table.columnCount() == 3
    assert "no WhatsApp assignments" in preview.hint.text()
    assert all(c.isHidden() for c in preview.pickers.values())
    page.back.click()
    page.catalog.rows[0].manage.click()
    page.editor.tabs.bar.setCurrentIndex(4)
    assert preview.table.columnCount() == 3
    assert preview.table.item(0, 1).text() == "Allowed"
    assert preview.configure.isHidden()
    assert "integrations" not in panel._page_widgets


@pytest.mark.parametrize("live", [True, False])
def test_scheduled_permissions_identify_missing_skills_and_sources(live, monkeypatch):
    from roomkit_assistant.skill_tasks import service

    monkeypatch.setattr(service, "available", lambda: True)
    name = "manage_automations"

    def check(*tools, skills='["news-watch"]', **overrides):
        settings = {**READY, "enabled_skills": skills, **overrides}
        agent = MATCHA.model_copy(
            update={"tools": (name, *tools), "provider": "", "model": "", "voice": ""}
        )
        return checks.desktop(settings, agent, [name], live=live)[name]

    local = check("skill:custom", skills='["custom"]')
    assert local.state == "Off" and local.target == "tools_skills:skills"
    assert "Custom skills" in local.reason
    missing = check("skill:custom", skills='["custom","news-watch"]')
    assert missing.state == "Off" and missing.target == "profile:tools"
    assert "news-watch" in missing.reason
    web = check("skill:news-watch", "web_search")
    assert web.state == "Off" and web.target == "profile:tools"
    assert "Read web pages" in web.reason and "Search the web" not in web.reason
    full = ("skill:news-watch", "web_search", "web_fetch")
    global_off = check(*full, disabled_tools='["web_search"]')
    assert global_off.target == checks.TOOLS and global_off.focus == "web_search"
    assert "Search the web" in global_off.reason
    cards = check(*full)
    assert cards.state == "Check" and "Assistant cards" in cards.reason
    assert check(*full, "show_card").state == "Allowed"
    briefing = ("skill:morning-briefing", "show_card")
    for source, extra in (("get_weather", {}), ("get_agenda", {"calendar_provider": "test"})):
        assert check(*briefing, source, skills='["morning-briefing"]', **extra).state == "Allowed"
    no_source = check(*briefing, skills='["morning-briefing"]')
    assert no_source.state == "Off" and "Daily agenda" in no_source.reason
    partial = check(
        *briefing, "get_weather", "skill:news-watch", skills='["morning-briefing","news-watch"]'
    )
    assert partial.state == "Check" and "Read web pages" in partial.reason
    monkeypatch.setattr(service, "available", lambda: False)
    unavailable = check(*full, "show_card")
    assert unavailable.state == "Off" and "roomkit-tools" in unavailable.reason


def test_scheduled_permissions_link_opens_missing_web_tool(qtbot, monkeypatch):
    from roomkit_assistant.skill_tasks import service

    monkeypatch.setattr(service, "available", lambda: True)
    agent = MATCHA.model_copy(
        update={"tools": ("manage_automations", "web_search", "skill:news-watch")}
    )
    save_settings({**READY, "agent_profiles": library(agent), "enabled_skills": '["news-watch"]'})
    panel, page, preview = panel_for(qtbot)
    row = list(preview._titles).index("manage_automations")
    preview.table.setCurrentCell(row, 1)
    assert "Read web pages" in preview.reason.text()
    preview.link.click()
    assert list(page.editor.tools.toggles) == ["web_fetch"]
    assert not page.editor.tools.toggles["web_fetch"].isChecked()
    assert page.profiles[agent.id] == agent
