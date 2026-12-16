"""The Communications tab shares accounts and contacts but keeps permissions separate."""

import json
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QLabel

from roomkit_assistant import phone_tools
from roomkit_assistant.message_backends import WHATSAPP_MESSAGES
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
    page.tabs.bar.setCurrentIndex(6)
    assert page.tool_search.isHidden()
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
    assert not page.tool_search.isHidden()
    page.tabs.bar.setCurrentIndex(6)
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
        ("contacts", "contacts"),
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
    assert page.tool_search.mode.hasFocus()
