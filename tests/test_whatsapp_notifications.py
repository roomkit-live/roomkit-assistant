"""Synthetic requests, native notification signals and offscreen fallback banners."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import test_event_notifications
import test_whatsapp_guests
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QSystemTrayIcon
from test_event_notifications import mac_center
from test_whatsapp_access import OTHER, verified
from test_whatsapp_accounts import configure, open_page
from test_whatsapp_chat import until
from test_whatsapp_guests import FIRST, SECOND, A, B, text

from roomkit_assistant import tray, whatsapp_chat
from roomkit_assistant import whatsapp_guests as guests
from roomkit_assistant.settings import save_settings
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.widgets import main_window
from roomkit_assistant.widgets.settings import SettingsPanel

linked = test_whatsapp_guests.linked
service = test_event_notifications.service


@pytest.mark.parametrize("platform", ["darwin", "win32", "linux"])
def test_native_guest_click_and_expiry(service, monkeypatch, platform):
    monkeypatch.setattr(tray, "sys", SimpleNamespace(platform=platform))
    if platform == "darwin":
        mac_center(monkeypatch, object())
    clicked = Mock()
    service.guests_requested.connect(clicked)
    assert not service._guests.isVisible()
    service.on_guest_requests(1, True)
    service._tray.showMessage.assert_called_once_with(
        "WhatsApp access request",
        "Review pending requests in Guests.",
        QSystemTrayIcon.MessageIcon.Information,
        5000,
    )
    assert service._event_banner is None
    assert service._guests.isVisible() and "(1)" in service._guests.text()
    service._tray.messageClicked.emit()
    clicked.assert_called_once_with()
    service._guests.trigger()
    assert clicked.call_count == 2
    service.on_guest_requests(2, True)
    service.on_text_ready("dictation")
    service._tray.messageClicked.emit()
    assert clicked.call_count == 2
    service.on_guest_requests(3, True)
    service.on_guest_requests(0, False)
    service._tray.messageClicked.emit()
    assert not service._guests.isVisible() and clicked.call_count == 2


def test_fallback_routes_only_the_visible_banner(service, qtbot, monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, "supportsMessages", lambda: False)
    reviews, activity = Mock(), Mock()
    service.guests_requested.connect(reviews)
    service.activity_requested.connect(activity)
    service.on_guest_requests(1, True)
    banner = service._event_banner
    qtbot.addWidget(banner)
    assert banner.isVisible() and "Review WhatsApp" in banner.open_activity.accessibleName()
    qtbot.mouseClick(banner.open_activity, Qt.LeftButton)
    reviews.assert_called_once_with()
    activity.assert_not_called()
    service.on_guest_requests(2, True)
    service.on_event("Activity", "Download")
    service.on_guest_requests(0, False)
    assert banner.isVisible()
    qtbot.mouseClick(banner.open_activity, Qt.LeftButton)
    activity.assert_called_once_with()
    service.on_guest_requests(1, True)
    service.on_guest_requests(0, False)
    assert not banner.isVisible()
    service._tray.showMessage.assert_not_called()


async def test_notify_only_on_new_pending_request_and_allow_muting(linked, service, monkeypatch):
    mac_center(monkeypatch, object())
    role = verified(Slot.PRIMARY.device())
    policy = guests.Guests(grant=role.guest_grant, requests=True)
    requests = guests.Requests()
    requests.changed.connect(service.on_guest_requests)
    requests.sync(policy)
    requests.add(policy.grant, A)
    requests.add(policy.grant, A)
    requests.add("stale", B)
    assert service._tray.showMessage.call_count == 1
    requests.add(policy.grant, B)
    assert service._tray.showMessage.call_count == 2
    assert "(2)" in service._guests.text()
    requests.sync(policy.model_copy(update={"approved": (FIRST,)}))
    assert "(1)" in service._guests.text()
    requests.dismiss(policy.grant, SECOND)
    assert not service._guests.isVisible()
    requests.sync(policy.model_copy(update={"notify_requests": False}))
    requests.add(policy.grant, A)
    assert service._guests.isVisible()
    requests.sync(None)
    assert not service._guests.isVisible()
    requests.sync(policy)
    monkeypatch.setattr(guests, "_REQUEST_TTL", 0)
    requests.add(policy.grant, A)
    await until(lambda: not service._guests.isVisible())
    assert service._tray.showMessage.call_count == 3


@pytest.mark.parametrize("slot", list(Slot))
def test_guest_notification_switch_is_per_account(qtbot, linked, slot):
    role, _ = configure(linked, slot)
    page = open_page(qtbot)
    panel = page.communications
    panel.reveal_search_target("communications.guests.number")
    ui = panel.guests
    assert ui.notify_requests.isChecked() and not ui.notify_requests.isEnabled()
    ui.requests.click()
    assert ui.notify_requests.isEnabled()
    ui.notify_requests.click()
    save_settings(panel.get_settings())
    assert not guests.Guests.read(slot.read(guests.SETTING), role).notify_requests
    assert slot.other.read(guests.SETTING) == "{}"


@pytest.mark.parametrize("slot", list(Slot))
async def test_click_reviews_real_pending_list_without_approval_or_losing_edits(
    slot, linked, monkeypatch, qtbot, qapp
):
    from roomkit_assistant.app import _wire_tray_and_dictation

    role, _ = configure(linked, slot)
    policy = guests.Guests(grant=role.guest_grant, requests=True)
    save_settings(slot.store({guests.SETTING: policy.model_dump_json()}))
    chat = whatsapp_chat.chat_service()
    monkeypatch.setattr(main_window, "chat_service", lambda: chat)
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(tray, "_has_notification_host", lambda: True)
    window = main_window.MainWindow()
    qtbot.addWidget(window)
    service = tray.TrayService(window)
    monkeypatch.setattr(service._tray, "showMessage", Mock())
    log = _wire_tray_and_dictation(qapp, window, window._stt, service)
    qtbot.addWidget(log)
    chat.start()
    try:
        listener = chat.for_slot(slot)
        await until(lambda: listener.connected)
        source = slot.device().source
        await source.receive(text(A, "hello"))
        await source.receive(text(A, "!access", is_offline=True))
        service._tray.showMessage.assert_not_called()
        await source.receive(text(A, "!access"))
        await source.receive(text(A, "!accès"))
        assert service._tray.showMessage.call_count == 1
        args = str(service._tray.showMessage.call_args)
        assert all(value not in args for value in (OTHER, A.lid, "!access", "0987"))
        # Starting from the tray with Settings closed must reveal the right
        # assistant. Inspect the actual modal dialog, then let the click return.
        if slot is Slot.PRIMARY:
            opened = []

            def inspect_dialog():
                current = qapp.activeModalWidget()
                if isinstance(current, SettingsPanel):
                    try:
                        panel = current.page("integrations").communications
                        opened.append((panel.whatsapp.slot, panel.guests.pending.currentData()))
                    finally:
                        current.close()

            QTimer.singleShot(100, inspect_dialog)
            service._tray.messageClicked.emit()
            assert opened == [(slot, FIRST)]
            await until(lambda: listener.connected)

        dialog = SettingsPanel(window)
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitUntil(lambda: qapp.activeModalWidget() is dialog)
        if slot is Slot.SECOND:
            service._tray.messageClicked.emit()
        else:
            service._guests.trigger()
        comm = dialog.page("integrations").communications
        assert comm.whatsapp.slot is slot and comm.views.bar.currentIndex() == 2
        assert comm.guests.pending.isVisible()
        assert comm.guests.pending.currentData() == FIRST
        assert not listener._session.guests.policy.approved
        comm.guests.name.setText("Unsaved")
        await source.receive(text(B, "!access"))
        service._guests.trigger()
        assert comm.guests.name.text() == "Unsaved"
        assert comm.guests.pending.count() == 3 and not comm.guests.allow.isEnabled()
        source.send_text.assert_not_awaited()
        comm.guests.pending.setCurrentIndex(1)
        comm.guests.dismiss.click()
        comm.guests.pending.setCurrentIndex(1)
        comm.guests.allow.click()
        await until(lambda: source.send_text.await_count == 1)
        assert not service._guests.isVisible()
        assert source.send_text.await_args.args[0] == B.lid
        dialog.close()
    finally:
        await window.shutdown()


async def test_muting_requests_preserves_the_running_assistant(linked):
    role, _ = configure(linked)
    policy = guests.Guests(grant=role.guest_grant, requests=True)
    save_settings({guests.SETTING: policy.model_dump_json()})
    chat = whatsapp_chat.chat_service()
    changes = []
    chat.requests.changed.connect(lambda *args: changes.append(args))
    chat.start()
    try:
        await until(lambda: chat.connected)
        session = chat._session
        await session.source.receive(text(A, "!access"))
        muted = policy.model_copy(update={"notify_requests": False})
        save_settings({guests.SETTING: muted.model_dump_json()})
        chat.apply()
        await chat._sync()
        assert chat._session is session and session.allowed()
        await session.source.receive(text(B, "!access"))
        assert changes == [(1, True), (2, False)]
        assert set(chat.requests.pending(role.guest_grant)) == {FIRST, SECOND}
    finally:
        await chat.stop()
