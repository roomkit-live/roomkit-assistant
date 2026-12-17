"""Exercise profile assignment drafts without contacting WhatsApp."""

import pytest
import test_whatsapp_guests
from PySide6.QtCore import Qt
from test_agent_permissions import KEY, assign
from test_whatsapp_agents import MATCHA, SECONDARY, library
from test_whatsapp_guests import FIRST, SECOND

from roomkit_assistant import agent_whatsapp_permissions as wa
from roomkit_assistant import whatsapp_access as access
from roomkit_assistant import whatsapp_groups as groups
from roomkit_assistant import whatsapp_guests as guests
from roomkit_assistant.agent_assignments import bindings, reassign
from roomkit_assistant.agent_profiles import CONVERSATION
from roomkit_assistant.desktop_profiles import SETTING
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.widgets.settings.panel import SettingsPanel

linked = test_whatsapp_guests.linked


def show_page(qtbot, *, first=False):
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.setAttribute(Qt.WA_DontShowOnScreen)
    panel.resize(820, 620)
    panel.show()
    if first:
        panel._navigate("integrations")
    panel._navigate("agent_profiles")
    page = panel.page("agent_profiles")
    page.catalog.rows[1].manage.click()
    page.editor.tabs.bar.setCurrentIndex(5)
    return panel, page, page.assignments


def row(tab, role, guest=None):
    return next(
        r for target, r in tab.rows.items() if target.role == role and target.guest == guest
    )


def choose(combo, key):
    index = combo.findData(key) if key is not None else 0
    assert index >= 0 and combo.isEnabled()
    combo.setCurrentIndex(index)
    assert combo.currentData() == key


@pytest.mark.parametrize("slot", list(Slot))
def test_assignments_are_local_until_save_and_do_not_touch_permissions(
    qtbot, linked, slot, monkeypatch
):
    account, original, grant = assign(linked, slot)
    before = load_settings()
    monkeypatch.setattr(Slot, "device", lambda _: pytest.fail("Should not inspect a device"))
    panel, page, tab = show_page(qtbot)
    assert tab.scope.currentText() == "This agent (5)"
    assert len(tab.rows) == 5
    assert "1 following" in row(tab, wa.GUEST).detail.text()
    assert FIRST.suffix in row(tab, wa.GUEST, FIRST).choice.accessibleName()
    assert FIRST.phone not in repr(bindings(before)) and KEY not in repr(bindings(before))
    assert page._whatsapp[MATCHA.id] == 4
    assert not panel._scrolls["agent_profiles"].horizontalScrollBar().maximum()
    assert not page.catalog.rows[1].remove_button.isEnabled()
    choose(row(tab, wa.OWNER).choice, SECONDARY.id)
    choose(row(tab, wa.GROUP).choice, "")
    choose(row(tab, wa.GUEST).choice, SECONDARY.id)
    assert row(tab, wa.GUEST, FIRST).choice.currentData() is None
    assert SECONDARY.name in row(tab, wa.GUEST, FIRST).choice.currentText()
    assert row(tab, wa.GUEST, SECOND).choice.currentData() == MATCHA.id
    choose(row(tab, wa.GUEST, SECOND).choice, None)
    assert "2 following" in row(tab, wa.GUEST).detail.text()
    assert page.catalog.rows[1].remove_button.isEnabled()
    assert not page.catalog.rows[2].remove_button.isEnabled()
    assert "integrations" not in panel._page_widgets
    assert load_settings()[slot.key(guests.SETTING)] == original.model_dump_json()
    page.editor.tabs.bar.setCurrentIndex(4)
    assert page.editor.permissions.table.columnCount() == 3
    panel.accept()
    after = load_settings()
    assert {k for k in before if after[k] != before[k]} == {
        slot.key(access.OWNER_CHAT),
        slot.key(guests.SETTING),
        slot.other.key(groups.SETTING),
    }
    chat = access.OwnerChat.read(slot.read(access.OWNER_CHAT), account)
    assert chat.agent_id == SECONDARY.id and chat.incoming_calls and chat.web_search
    policy = guests.Guests.read(slot.read(guests.SETTING), account)
    assert policy.chat_for(FIRST).agent_id == policy.chat_for(SECOND).agent_id == SECONDARY.id
    assert policy.chat_for(SECOND).model_copy(update={"agent_id": MATCHA.id}) == original.chat_for(
        SECOND
    )
    saved = groups.Grants.read(slot.other.read(groups.SETTING))
    assert saved.profiles[KEY].agent_id == ""
    assert saved.profiles[KEY].model_copy(update={"agent_id": MATCHA.id}) == grant.profiles[KEY]


@pytest.mark.parametrize("first", [False, True])
def test_drafts_follow_both_pages_and_only_the_targeted_guest(qtbot, linked, first):
    account, _, _ = assign(linked)
    panel, page, tab = show_page(qtbot, first=first)
    choose(row(tab, wa.GUEST, FIRST).choice, "")
    row(tab, wa.GUEST, SECOND).open.click()
    comm = panel.page("integrations").communications
    assert comm.guests.slot == Slot.SECOND and comm.guests.approved.currentData() == SECOND
    comm.guests.permissions.web_search.setChecked(False)
    choose(comm.guests.permissions.agent.choice, SECONDARY.id)
    panel._sidebar.select_page("agent_profiles")
    tab.scope.setCurrentIndex(1)
    assert row(tab, wa.GUEST, FIRST).choice.currentData() == ""
    assert row(tab, wa.GUEST, SECOND).choice.currentData() == SECONDARY.id
    choose(row(tab, wa.GUEST).choice, SECONDARY.id)
    choose(row(tab, wa.GUEST, FIRST).choice, MATCHA.id)
    assert comm.guests.approved.currentData() == SECOND
    choose(row(tab, wa.GUEST, SECOND).choice, None)
    assert comm.guests.permissions.agent.key is None
    assert comm.guests.permissions.agent.effective == SECONDARY.id
    choose(row(tab, wa.OWNER).choice, "")
    assert comm.access.private_chat.name.isEnabled()
    panel.accept()
    policy = guests.Guests.read(Slot.SECOND.read(guests.SETTING), account)
    assert policy.chat_for(FIRST).agent_id == MATCHA.id
    assert policy.chat_for(SECOND).agent_id == SECONDARY.id
    assert not policy.chat_for(SECOND).web_search and policy.chat_for(SECOND).incoming_calls
    assert access.OwnerChat.read(Slot.SECOND.read(access.OWNER_CHAT), account).agent_id == ""


def test_loaded_group_titles_are_temporary_and_never_looked_up(qtbot, linked):
    assign(linked)
    panel, page, tab = show_page(qtbot)
    row(tab, wa.GROUP).open.click()
    comm = panel.page("integrations").communications
    assert comm.groups.slot == Slot.PRIMARY
    linked[Slot.PRIMARY].list_groups.assert_not_called()
    comm.groups._populate({KEY: "Tea club", "1" * 64: "Other"})
    assert comm.groups.choice.currentData() == KEY
    comm.groups.instructions.setPlainText("Local instructions")
    panel._sidebar.select_page("agent_profiles")
    tab.search.setText("Tea club")
    assert not row(tab, wa.GROUP).isHidden() and row(tab, wa.OWNER).isHidden()
    choose(row(tab, wa.GROUP).choice, SECONDARY.id)
    assert comm.groups.agent.key == SECONDARY.id
    assert comm.groups.instructions.toPlainText() == "Local instructions"
    assert comm.groups.choice.currentData() == KEY
    panel.accept()
    raw = Slot.PRIMARY.read(groups.SETTING)
    assert "Tea club" not in raw
    assert groups.Grants.read(raw).profiles[KEY].agent_id == SECONDARY.id
    linked[Slot.PRIMARY].list_groups.assert_not_called()


def test_editor_can_assign_a_new_profile_and_change_defaults_without_other_pages(qtbot):
    save_settings({"agent_profiles": library(MATCHA, SECONDARY)})
    panel, page, tab = show_page(qtbot)
    assert not tab.rows and tab.controls.isHidden()
    tab.chat_default.click()
    assert tab.chat.currentData() == MATCHA.id
    choose(tab.calls, SECONDARY.id)
    assert "conversation" not in panel._page_widgets and "integrations" not in panel._page_widgets
    assert not page.catalog.rows[1].remove_button.isEnabled()
    choose(tab.chat, CONVERSATION)
    assert page.catalog.rows[1].remove_button.isEnabled()
    page.back.click()
    page.catalog.rows[0].manage.click()
    page.editor.tabs.bar.setCurrentIndex(5)
    assert tab.whatsapp.isHidden()
    assert tab.calls.currentData() == SECONDARY.id
    panel.accept()
    assert load_settings()[SETTING] == CONVERSATION
    assert load_settings()["phone_profile_id"] == SECONDARY.id


def test_stale_or_conflicting_approvals_cannot_be_reassigned(linked):
    access_record, policy, grant = assign(linked)
    snapshot = load_settings()
    group = next(b for b in bindings(snapshot) if b.target.group)
    owner = next(b for b in bindings(snapshot) if b.target.role == wa.OWNER)
    guest = next(b for b in bindings(snapshot) if b.target.guest == FIRST)
    assert not reassign(snapshot, owner, None)
    assert not reassign(snapshot, group, None)
    revoked = policy.model_copy(update={"approved": (SECOND,)})
    changed = {**snapshot, Slot.SECOND.key(guests.SETTING): revoked.model_dump_json()}
    assert not reassign(changed, guest, SECONDARY.id)
    replaced = access_record.model_copy(update={"revision": "5" * 32})
    changed = {**snapshot, Slot.SECOND.key(access.SETTING): replaced.model_dump_json()}
    assert not reassign(changed, owner, SECONDARY.id)
    assert not reassign(changed, guest, SECONDARY.id)
    duplicate = {**snapshot, Slot.SECOND.key(groups.SETTING): grant.model_dump_json()}
    assert not reassign(duplicate, group, "")
    assert all(b.blocked for b in bindings(duplicate) if b.target.group)


def test_unassigned_chat_and_paused_account_stay_private(qtbot, linked):
    account, policy, _ = assign(linked)
    override = guests.GuestPermissions(guest=FIRST, agent_id="")
    policy = policy.model_copy(update={"permissions": (*policy.permissions, override)})
    save_settings(
        {
            "whatsapp_enabled": False,
            Slot.SECOND.key(guests.SETTING): policy.model_dump_json(),
        }
    )
    panel, page, tab = show_page(qtbot)
    assert "WhatsApp is off" in tab.hint.text()
    assert row(tab, wa.GUEST, FIRST).isHidden()
    tab.scope.setCurrentIndex(1)
    tab.search.setText(FIRST.suffix)
    assert not row(tab, wa.GUEST, FIRST).isHidden()
    choose(row(tab, wa.GUEST, FIRST).choice, SECONDARY.id)
    panel.accept()
    saved = load_settings()
    assert saved["whatsapp_enabled"] is False
    edited = guests.Guests.read(Slot.SECOND.read(guests.SETTING), account)
    assert edited.approved == policy.approved
    assert edited.chat_for(FIRST).agent_id == SECONDARY.id
    assert not edited.chat_for(FIRST).incoming_calls and not edited.chat_for(FIRST).web_search


def test_default_changes_keep_pending_agents_and_existing_choices(qtbot, linked):
    assign(linked)
    panel, page, tab = show_page(qtbot)
    page.back.click()
    new = SECONDARY.model_copy(update={"id": "c" * 32, "name": "Travel"})
    page._create(new)
    page.editor.tabs.bar.setCurrentIndex(5)
    assert tab.scope.currentIndex() == 1
    choose(row(tab, wa.GUEST).choice, new.id)
    assert new.name in row(tab, wa.GUEST, FIRST).choice.currentText()
    assert row(tab, wa.GUEST, SECOND).choice.currentData() == MATCHA.id
    tab.make_default.click()
    row(tab, wa.GUEST).open.click()
    comm = panel.page("integrations").communications
    assert comm.guests.agent.choice.currentText() == new.name
    assert comm.calls.profiles.current == new.id
    choose(comm.guests.agent.choice, MATCHA.id)
    panel._sidebar.select_page("agent_profiles")
    assert row(tab, wa.GUEST).choice.currentData() == MATCHA.id
    assert tab.calls.currentData() == new.id
