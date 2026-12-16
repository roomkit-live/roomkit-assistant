"""Unlink uses only the selected account. No live WhatsApp session is opened."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLabel

from roomkit_assistant import phone_tools, whatsapp_chat, whatsapp_groups
from roomkit_assistant.message_backends import WHATSAPP_MESSAGES
from roomkit_assistant.settings import load_setting, load_settings, save_settings
from roomkit_assistant.widgets.settings.integrations_page import IntegrationsPage


@pytest.fixture
def linked(qtbot, tmp_path, monkeypatch):
    device = SimpleNamespace(
        account="15550002222", directory=tmp_path, label="WhatsApp · ••••2222", line_busy=False
    )

    async def remove(*, local_only):
        device.account = device.label = None

    device.unlink = AsyncMock(side_effect=remove)
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: device)
    service = whatsapp_chat.WhatsAppChat()
    monkeypatch.setattr(whatsapp_chat, "chat_service", lambda: service)
    grant = whatsapp_chat.account_key(device)
    groups = whatsapp_groups.Grants(
        account=grant, profiles={"a" * 64: whatsapp_groups.Profile(name="Matcha")}
    )
    save_settings(
        {
            "whatsapp_enabled": True,
            "phone_whatsapp_enabled": True,
            WHATSAPP_MESSAGES: True,
            whatsapp_chat.SETTING: grant,
            whatsapp_groups.SETTING: groups.model_dump_json(),
            "phone_contacts": "Example = +12025550123",
        }
    )
    page = IntegrationsPage(load_settings())
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(6)
    page.communications.configure.click()
    return device, page, page.communications.whatsapp


async def until(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(0.01)


async def test_switch_from_stale_marker_to_another_qr_account(qtbot, monkeypatch, tmp_path):
    storage = pytest.importorskip("roomkit_providers.whatsapp.personal.device")
    if not hasattr(storage.WhatsAppDevice, "unlink"):
        pytest.skip("Requires a provider that supports unlinking")
    # This empty SQLite store has no credentials. The provider must never
    # connect it to attempt logout. Explicit local removal should still work.
    (tmp_path / "device.db").touch()
    marker = tmp_path / "account"
    marker.write_text("15550002222")
    monkeypatch.setattr(phone_tools, "whatsapp_device", lambda: storage.WhatsAppDevice(tmp_path))
    service = whatsapp_chat.WhatsAppChat()
    monkeypatch.setattr(whatsapp_chat, "chat_service", lambda: service)
    save_settings({"whatsapp_enabled": True, WHATSAPP_MESSAGES: True})
    page = IntegrationsPage(load_settings())
    qtbot.addWidget(page)
    page.tabs.bar.setCurrentIndex(6)
    page.communications.configure.click()
    link = page.communications.whatsapp
    link.unlink_button.click()
    dialog = link._dialog
    dialog.confirm.click()
    await until(lambda: dialog.buttons.isEnabled())
    assert marker.exists() and not dialog.local.isHidden()
    dialog.local.click()
    await until(lambda: link._dialog is None)
    assert not marker.exists()
    peer = Mock(state="qr", qr="synthetic", finished=False)
    monkeypatch.setattr(storage, "Session", Mock(return_value=peer))
    link.button.click()
    timer = link._dialog.findChild(QTimer)
    timer.timeout.emit()
    assert not link._dialog.findChild(QLabel, "phone_whatsapp_qr").pixmap().isNull()
    peer.state, peer.account = "ready", "15550003333"
    timer.timeout.emit()
    peer.state, peer.finished = "closed", True
    timer.timeout.emit()
    assert link._dialog is None and marker.read_text() == "15550003333"
    assert "3333" in link.status.text() and link.unlink_button.isVisibleTo(page)
    assert not page.get_settings()[WHATSAPP_MESSAGES]


def test_cancel_preserves_account_and_permissions(linked, qtbot):
    device, page, link = linked
    assert link.unlink_button.isVisibleTo(page)
    link.unlink_button.click()
    dialog = link._dialog
    assert dialog.local.isHidden()
    qtbot.keyClick(dialog, Qt.Key.Key_Return)
    assert link._dialog is None
    device.unlink.assert_not_called()
    assert page.get_settings()[whatsapp_chat.SETTING] == whatsapp_chat.account_key(device)
    assert "Matcha" in load_setting(whatsapp_groups.SETTING)


async def test_unlink_clears_permissions_immediately_and_in_open_settings(linked):
    device, page, link = linked
    groups = page.communications.groups
    groups._populate({"a" * 64: "Synthetic group"})
    groups.name.setText("Unsaved name")
    link.unlink_button.click()
    dialog = link._dialog
    dialog.confirm.click()
    dialog.reject()
    assert link._dialog is dialog
    await until(lambda: link._dialog is None)
    device.unlink.assert_awaited_once_with(local_only=False)
    assert link.unlink_button.isHidden()
    assert link.button.isEnabled() and "QR" in link.button.text()
    for settings in (load_settings(), page.get_settings()):
        assert not settings[whatsapp_chat.SETTING]
        assert settings[whatsapp_groups.SETTING] == "{}"
        assert not settings["phone_whatsapp_enabled"]
        assert not settings[WHATSAPP_MESSAGES]
        assert settings["whatsapp_enabled"]
        assert settings["phone_contacts"] == "Example = +12025550123"
    assert not groups._drafts and not groups._titles
    device.account, device.label = "15550003333", "WhatsApp · ••••3333"
    link.refresh()
    assert "3333" in link.status.text()
    assert not page.communications.self_chat.toggle.isChecked()
    assert page.get_settings()[whatsapp_groups.SETTING] == "{}"


@pytest.mark.parametrize("reason", ["borrowed", "exclusive", "changed", "old"])
async def test_busy_changed_or_outdated_device_cannot_be_forced(linked, reason):
    device, _, link = linked
    link.unlink_button.click()
    dialog = link._dialog
    if reason == "borrowed":
        device.line_busy = True
    elif reason == "exclusive":
        device.unlink.side_effect = BlockingIOError()
    elif reason == "changed":
        device.account = "15550003333"
    else:
        del device.unlink
    dialog.confirm.click()
    await until(lambda: dialog.buttons.isEnabled())
    assert dialog.local.isHidden() and dialog.status.property("tone") == "error"
    if reason not in ("exclusive", "old"):
        device.unlink.assert_not_called()
    assert "Matcha" in load_setting(whatsapp_groups.SETTING)
    assert load_setting(WHATSAPP_MESSAGES)
    dialog.reject()


async def test_unconfirmed_removal_requires_explicit_local_consent(linked):
    device, _, link = linked
    remove = device.unlink.side_effect
    device.unlink.side_effect = RuntimeError("private failure")
    link.unlink_button.click()
    dialog = link._dialog
    dialog.confirm.click()
    await until(lambda: dialog.buttons.isEnabled())
    assert "private" not in dialog.status.text()
    assert "Linked devices" in dialog.status.text()
    assert not dialog.local.isHidden()
    assert "Matcha" in load_setting(whatsapp_groups.SETTING)
    device.unlink.assert_awaited_once_with(local_only=False)
    device.unlink.side_effect = remove
    dialog.local.click()
    await until(lambda: link._dialog is None)
    assert device.unlink.await_args_list == [call(local_only=False), call(local_only=True)]
    assert "Linked devices" in link.status.text()
    assert load_setting(whatsapp_groups.SETTING) == "{}"
