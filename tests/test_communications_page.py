"""The Communications tab shares accounts and contacts but keeps permissions separate."""

import json
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QLabel, QTextEdit

from roomkit_assistant import phone_tools
from roomkit_assistant.message_backends import WHATSAPP_MESSAGES
from roomkit_assistant.phone_contacts import saved_contacts
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.widgets.settings.integrations_page import IntegrationsPage
from roomkit_assistant.widgets.settings.panel import SettingsPanel
from roomkit_assistant.widgets.settings.whatsapp import WhatsAppLink


@pytest.fixture
def linked(monkeypatch):
    device = Mock(label="WhatsApp · ••••2222")
    monkeypatch.setattr(phone_tools, "whatsapp_device", Mock(return_value=device))
    return device


def test_one_link_and_independent_controls_survive_tab_changes(qtbot, linked):
    save_settings(
        {
            "phone_enabled": True,
            "phone_transport": "whatsapp",
            "phone_host": "sip.example",
            "phone_whatsapp_enabled": False,
            "phone_contacts": "Chloé = +12025550123",
            WHATSAPP_MESSAGES: True,
            "disabled_tools": '["send_message", "telephony_hangup", "web_search", "future"]',
        }
    )
    page = IntegrationsPage(load_settings())
    qtbot.addWidget(page)
    comm = page.communications
    assert not page.tools.findChildren(WhatsAppLink)
    assert page.findChildren(WhatsAppLink) == [comm.whatsapp]
    names = [
        label.text()
        for label in comm.findChildren(QLabel, "settingsSectionTitle")
        if label.isVisibleTo(comm)
    ]
    assert names == ["Accounts", "Calls", "Contacts"]
    assert comm.whatsapp_enabled.isChecked()
    assert not comm.whatsapp.isVisibleTo(page)
    page.tabs.bar.setCurrentIndex(1)
    assert not hasattr(page, "tool_search")
    comm.configure.click()
    assert comm.whatsapp.isVisibleTo(page)
    assert comm.whatsapp_messages.isChecked() and not comm.send.isChecked()
    assert not comm.lookup.isEnabled()
    assert not comm.calls.agent.button.isChecked()
    comm.send.click()
    assert comm.lookup.isEnabled()
    comm.back.click()
    assert comm.configure.isVisibleTo(comm) and not comm.whatsapp.isVisibleTo(page)
    comm.calls.enabled.click()
    comm.configure.click()
    assert comm.lookup.isEnabled()
    assert comm.send.isVisibleTo(page)
    comm.whatsapp_messages.click()
    assert not comm.send.isVisibleTo(page)
    assert not comm.lookup.isEnabled()
    comm.whatsapp_messages.click()
    page.tabs.bar.setCurrentIndex(3)
    assert page.events.isVisibleTo(page)
    page.tabs.bar.setCurrentIndex(1)
    saved = page.get_settings()
    assert saved["phone_host"] == "sip.example"
    assert saved["phone_contacts"] == "Chloé = +12025550123"
    assert not saved["phone_enabled"] and not saved["phone_whatsapp_enabled"]
    assert saved[WHATSAPP_MESSAGES]
    assert set(json.loads(saved["disabled_tools"])) == {"telephony_hangup", "web_search", "future"}
    linked.pair.assert_not_called()
    linked.send_text.assert_not_called()


def test_search_can_focus_unlink_without_starting_it(qtbot, qapp, linked):
    linked.account = "15550002222"
    save_settings({"whatsapp_enabled": True})
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.activateWindow()
    panel.resize(panel.minimumSize())
    panel._search.setText("changer de compte WhatsApp")
    panel._search_results.activate_current()
    qapp.processEvents()
    link = panel.page("integrations").communications.whatsapp
    assert link.unlink_button.hasFocus()
    assert link._dialog is None
    linked.unlink.assert_not_called()


@pytest.mark.parametrize(
    ("query", "target"),
    [
        ("QR WhatsApp", "whatsapp_enabled"),
        ("dissocier WhatsApp", "whatsapp_enabled"),
        ("groupes WhatsApp", "whatsapp_enabled"),
        ("compte SIP", "sip.fields.phone_host"),
        ("appels", "calls.enabled"),
        ("agent téléphonique", "calls.profiles.choice"),
        ("message WhatsApp", "whatsapp_enabled"),
        ("contacts", "manage_contacts"),
    ],
)
def test_search_finds_communications_without_granting_access(qtbot, qapp, linked, query, target):
    calls = query == "agent téléphonique"
    save_settings({"phone_enabled": calls})
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.activateWindow()
    panel.resize(panel.minimumSize())
    panel._search.setText(query)
    panel._search_results.activate_current()
    qapp.processEvents()
    page = panel.page("integrations")
    assert page.tabs.bar.tabText(page.tabs.bar.currentIndex()) == "Communications"
    assert panel._resolve(page.communications, target).hasFocus()
    assert panel._scrolls["integrations"].horizontalScrollBar().maximum() == 0
    assert page.communications.calls.enabled.isChecked() == calls
    assert page.communications.whatsapp_enabled.isChecked() == calls
    assert not page.communications.whatsapp_messages.isChecked()
    linked.pair.assert_not_called()
    panel._search.setText("Tool search")
    panel._search_results.activate_current()
    qapp.processEvents()
    assert panel._current_page_key == "tools_skills"
    assert panel.page("tools_skills").tool_search.mode.hasFocus()


def test_contacts_are_only_edited_on_the_full_page(qtbot):
    page = IntegrationsPage(
        {
            "phone_contacts": "Chloé=101\nBureau = 102\nAndré = +14185550123",
            "whatsapp_enabled": False,
        }
    )
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(1)
    comm = page.communications
    editor = page.contacts_editor
    assert not comm.findChildren(QTextEdit, "phone_contacts")
    assert comm.manage_contacts.isVisibleTo(page)
    comm.manage_contacts.click()
    assert editor.isVisibleTo(page) and not page.tabs.isVisibleTo(page)
    assert not comm.detail.isVisibleTo(page)
    assert [(r.name.text(), r.number.text()) for r in editor.rows] == [
        ("Chloé", "101"),
        ("Bureau", "102"),
        ("André", "+14185550123"),
    ]
    editor.rows[1].name.setText("Réception")
    editor.rows[1].number.setText("301")
    editor.add.click()
    editor.rows[-1].name.setText("Marie")
    editor.rows[-1].number.setText("+1 (514) 555-0180")
    editor.rows[2].remove.click()
    expected = "Chloé=101\nRéception = 301\nMarie = +15145550180"
    assert page.get_settings()["phone_contacts"] == expected
    assert list(saved_contacts(expected).search("reception")) == [("Réception", "301")]
    editor.back.click()
    assert comm.manage_contacts.isVisibleTo(page)
    assert not editor.isVisibleTo(page)
    assert comm.get_settings()["phone_contacts"] == expected
    assert not comm.whatsapp_enabled.isChecked() and not comm.calls.enabled.isChecked()
    comm.manage_contacts.click()
    assert [row.name.text() for row in editor.rows] == ["Chloé", "Réception", "Marie"]
    assert editor.undo.isVisibleTo(page)


def test_contacts_keep_original_lines_and_undo_removals_in_order(qtbot):
    original = "Chloé=101\nIncomplete\nPaul = bad number\nChloé = +14185550123"
    page = IntegrationsPage({"phone_contacts": original})
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(1)
    page.communications.manage_contacts.click()
    editor = page.contacts_editor
    assert editor.rows[1].feedback.isVisibleTo(page)
    assert editor.rows[2].feedback.isVisibleTo(page)
    editor.add.click()
    assert page.get_settings()["phone_contacts"] == original
    editor.rows[1].remove.click()
    editor.rows[0].remove.click()
    assert page.get_settings()["phone_contacts"] == "Paul = bad number\nChloé = +14185550123"
    editor.undo.click()
    editor.undo.click()
    assert page.get_settings()["phone_contacts"] == original
    for row in editor.rows.copy():
        row.remove.click()
    assert editor.empty.isVisibleTo(page)
    assert page.get_settings()["phone_contacts"] == ""


def test_contacts_from_search_save_on_close_without_going_back(qtbot, qapp):
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.activateWindow()
    panel._search.setText("gérer contacts")
    panel._search_results.activate_current()
    page = panel.page("integrations")
    editor = page.contacts_editor
    qtbot.waitUntil(editor.add.hasFocus)
    assert editor.empty.isVisible()
    editor.add.click()
    row = editor.rows[0]
    qtbot.waitUntil(row.name.hasFocus)
    qtbot.keyClicks(row.name, "Maison")
    qtbot.keyClick(row.name, Qt.Key_Return)
    assert row.number.hasFocus() and not row.feedback.isVisible()
    qtbot.keyClicks(row.number, "104")
    panel._search.setText("contacts")
    panel._search_results.activate_current()
    qtbot.waitUntil(page.communications.manage_contacts.hasFocus)
    assert editor.serialize() == "Maison = 104"
    page.communications.manage_contacts.click()
    editor.rows[0].number.setText("105")
    panel._done_button.click()
    assert load_settings()["phone_contacts"] == "Maison = 105"


def test_long_contacts_list_reveals_added_row_and_returns_to_contacts_link(qtbot):
    save_settings({"phone_contacts": "\n".join(f"Office {i} = {100 + i}" for i in range(20))})
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.resize(panel.minimumSize())
    panel.show()
    panel.activateWindow()
    panel._navigate("integrations:communications")
    page = panel.page("integrations")
    scroll = panel._scrolls["integrations"]
    link = page.communications.manage_contacts
    link.click()
    editor = page.contacts_editor
    qtbot.waitUntil(lambda: scroll.verticalScrollBar().maximum() > 0)
    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
    editor.add.click()
    field = editor.rows[-1].name
    qtbot.waitUntil(field.hasFocus)
    assert field.visibleRegion().boundingRect() == field.rect()
    assert scroll.horizontalScrollBar().maximum() == 0
    editor.import_button.click()
    form = editor.importer
    qtbot.waitUntil(form.text.hasFocus)
    form.text.setPlainText("Office 1;101\nMissing;abc\nNew;701")
    qtbot.waitUntil(lambda: form.confirm.visibleRegion().boundingRect() == form.confirm.rect())
    assert form.text.visibleRegion().boundingRect() == form.text.rect()
    editor.back.click()
    qtbot.waitUntil(link.hasFocus)
    assert link.visibleRegion().boundingRect() == link.rect()
    assert scroll.horizontalScrollBar().maximum() == 0
    assert "701" not in page.get_settings()["phone_contacts"]


def test_contacts_paste_preview_is_optional_and_never_overwrites(qtbot):
    page = IntegrationsPage({"phone_contacts": "Marie = +15145550123"})
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(1)
    page.communications.manage_contacts.click()
    editor = page.contacts_editor
    form = editor.importer
    assert not form.text.isVisibleTo(page)
    editor.import_button.click()
    assert form.text.isVisibleTo(page)
    assert not form.confirm.isEnabled()
    form.text.setPlainText(
        'nom;tel\nmarie;+1 (514) 555-0123\nMarie;102\n"Chloé; accueil";103\n'
        "Chloé B;+1 (514) 555-0124\nMarie;102\n;105\nInvalid;abc\nExtra;123;456\n"
    )
    assert form.confirm.text() == "Import 3 contacts"
    assert "2 duplicates" in form.feedback.text()
    assert "7, 8, 9" in form.feedback.text()
    assert page.get_settings()["phone_contacts"] == "Marie = +15145550123"
    form.confirm.click()
    expected = "Marie = +15145550123\nMarie = 102\nChloé; accueil = 103\nChloé B = +15145550124"
    assert page.get_settings()["phone_contacts"] == expected
    assert form.isHidden() and not form.text.toPlainText()
    assert list(saved_contacts(expected).search("Marie")) == [
        ("Marie", "+15145550123"),
        ("Marie", "102"),
    ]
    editor.import_button.click()
    form.text.setPlainText("Marie;102")
    assert not form.confirm.isEnabled()
    editor.rows[1].number.setText("104")
    assert form.confirm.text() == "Import 1 contact"
    form.cancel.click()
    assert form.isHidden() and not form.text.toPlainText()
    assert editor.serialize() == expected.replace("102", "104")


def test_contact_csv_file_search_preview_and_persistence(qtbot, monkeypatch, tmp_path):
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.activateWindow()
    panel.resize(panel.minimumSize())
    panel._search.setText("import csv")
    panel._search_results.activate_current()
    editor = panel.page("integrations").contacts_editor
    qtbot.waitUntil(editor.import_button.hasFocus)
    form = editor.importer
    assert form.isHidden()
    editor.import_button.click()
    qtbot.waitUntil(form.text.hasFocus)
    path = tmp_path / "contacts.csv"
    path.write_bytes("Nom;Tél\r\nAndré;+14185550123\r\nRéception;101".encode("utf-8-sig"))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(path), ""))
    form.browse.click()
    assert form.confirm.text() == "Import 2 contacts"
    assert not editor.serialize()
    assert panel._scrolls["integrations"].horizontalScrollBar().maximum() == 0
    form.confirm.click()
    assert not form.isVisible()
    editor.rows[1].number.setText("102")
    panel._done_button.click()
    assert load_settings()["phone_contacts"] == "André = +14185550123\nRéception = 102"


def test_contact_csv_errors_and_unconfirmed_paste_leave_contacts_alone(
    qtbot, monkeypatch, tmp_path
):
    page = IntegrationsPage({"phone_contacts": "Chloé=101"})
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(1)
    page.communications.manage_contacts.click()
    editor = page.contacts_editor
    editor.import_button.click()
    form = editor.importer
    for text in ('"unclosed;102', "A=B;106", '"Two\nlines";104', "missing", "name;invalid"):
        form.text.setPlainText(text)
        assert not form.confirm.isEnabled()
        assert form.feedback.isVisibleTo(page)
    form.text.setPlainText("Reception;102")
    assert form.confirm.isEnabled()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: ("", ""))
    form.browse.click()
    assert form.text.toPlainText() == "Reception;102"
    path = tmp_path / "bad.csv"
    path.write_bytes(b"\xff\xfe")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(path), ""))
    form.browse.click()
    assert not form.confirm.isEnabled() and "UTF-8" in form.feedback.text()
    form.text.setPlainText("New;103")
    editor.back.click()
    page.communications.manage_contacts.click()
    assert form.isHidden() and not form.text.toPlainText()
    assert page.get_settings()["phone_contacts"] == "Chloé=101"
