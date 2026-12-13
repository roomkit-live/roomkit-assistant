"""Event alerts when a tray exists but its native notification center does not."""

import errno
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSystemTrayIcon

from roomkit_assistant import tray


@pytest.fixture
def service(qapp, monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    monkeypatch.setattr(QSystemTrayIcon, "supportsMessages", lambda: True)
    monkeypatch.setattr(tray, "sys", SimpleNamespace(platform="darwin"))
    service = tray.TrayService()
    monkeypatch.setattr(service._tray, "showMessage", Mock())
    return service


def mac_center(monkeypatch, center):
    api = SimpleNamespace(defaultUserNotificationCenter=lambda: center)
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(NSUserNotificationCenter=api))


def test_native_alert_only_once_when_the_center_exists(service, monkeypatch):
    mac_center(monkeypatch, object())
    service.on_event("Download finished", "report.pdf")
    service._tray.showMessage.assert_called_once_with(
        "Download finished", "report.pdf", QSystemTrayIcon.MessageIcon.Information, 5000
    )
    assert service._event_banner is None


def test_device_discovery_warning_fits_both_lines(service, monkeypatch, qtbot):
    from roomkit_assistant.network_events import _network_hint

    mac_center(monkeypatch, None)
    for path in ("satisfied", "localNetworkDenied", "unsatisfied", "unknown"):
        title, detail = _network_hint(errno.EHOSTUNREACH, path)
        service.on_event(title, detail)
        banner = service._event_banner
        assert banner.title.text() == title
        assert banner.detail.text() == detail
    qtbot.addWidget(banner)
    banner.dismiss()


def test_missing_center_uses_one_nonactivating_banner(service, monkeypatch, qtbot):
    mac_center(monkeypatch, None)
    opened = []
    service.activity_requested.connect(lambda: opened.append(True))
    service.on_event("New file", "first.pdf")
    banner = service._event_banner
    qtbot.addWidget(banner)
    assert banner.isVisible() and banner.timer.interval() == 5000
    assert banner.testAttribute(Qt.WA_ShowWithoutActivating)
    assert banner.windowFlags() & Qt.WindowDoesNotAcceptFocus
    assert banner.detail.height() >= banner.detail.fontMetrics().height()
    assert banner.title.height() >= banner.title.fontMetrics().height()
    service.on_event("Download finished", "<b>next</b>.pdf")
    assert service._event_banner is banner and banner.timer.isActive()
    assert banner.detail.text() == "<b>next</b>.pdf"
    assert banner.detail.textFormat() == Qt.PlainText
    qtbot.mouseClick(banner.close_button, Qt.LeftButton)
    assert not banner.isVisible() and not banner.timer.isActive()
    banner.timer.setInterval(30)
    service.on_event("New file", "a" * 90 + ".pdf")
    assert banner.detail.text().endswith(".pdf") and "…" in banner.detail.text()
    qtbot.waitUntil(banner.isHidden)
    assert not banner.detail.text() and not opened
    service._tray.showMessage.assert_not_called()


def test_other_platforms_follow_tray_capabilities(service, monkeypatch):
    monkeypatch.setattr(tray.sys, "platform", "linux")
    assert tray._has_notification_host()
    monkeypatch.setattr(QSystemTrayIcon, "supportsMessages", lambda: False)
    assert not tray._has_notification_host()
