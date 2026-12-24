"""macOS asks for each key another copy of the app saved: the app says so first."""

from __future__ import annotations

import sys

import pytest

from roomkit_assistant import mac_keychain
from roomkit_assistant.widgets import keychain_notice

_ASKED = [
    "roomkit-assistant:google:account",
    "roomkit-assistant:mcp_server:0f3c-id:header:authorization",
    "roomkit-assistant:settings:fish_audio_api_key",
    "roomkit-assistant:settings:phone_password",
    "roomkit-assistant:whatsapp-private-memory_second",
    "roomkit-auth:app:user-id:access:0",
    "roomkit-auth:app:user-id:refresh:0",
]


@pytest.fixture
def shown(qapp, monkeypatch):
    """The texts of the notices opened, answered at once."""
    texts: list[str] = []
    monkeypatch.setattr(
        keychain_notice.QMessageBox,
        "exec",
        lambda box: texts.append(f"{box.text()}\n{box.informativeText()}"),
    )
    return texts


def _announce(monkeypatch, accounts: list[str]) -> None:
    monkeypatch.setattr(mac_keychain, "accounts_to_ask", lambda service: accounts)
    keychain_notice.announce_keychain_questions()


def test_the_notice_says_how_many_keys_which_ones_and_what_to_answer(shown, monkeypatch):
    _announce(monkeypatch, _ASKED)

    (text,) = shown
    assert "up to 7 times" in text and "Always Allow" in text
    for name in ("Google account", "Fish Audio", "Phone password", "WhatsApp memory"):
        assert name in text
    assert "MCP servers" in text and "ChatGPT sign-in (2)" in text
    assert "-id" not in text and "other keys" not in text


def test_one_key_is_announced_in_the_singular(shown, monkeypatch):
    _announce(monkeypatch, _ASKED[:1])
    assert "for a saved key" in shown[0] and "times" not in shown[0]


def test_the_notice_comes_back_only_when_the_keys_left_change(shown, monkeypatch):
    for accounts in ([], _ASKED, _ASKED, _ASKED[2:], [], _ASKED[2:]):
        _announce(monkeypatch, accounts)
    assert ["7 times" in text for text in shown] == [True, False, False]


def test_a_keychain_that_cannot_be_looked_at_announces_nothing(monkeypatch):
    monkeypatch.setattr(mac_keychain, "_unlocked", lambda: False)
    assert mac_keychain.accounts_to_ask("svc") == []


@pytest.mark.skipif(sys.platform != "darwin", reason="the macOS keychain")
def test_the_windows_are_back_on_after_a_look(monkeypatch):
    switched: list[bool] = []
    real = mac_keychain._function

    def function(library: str, name: str, returns: object):
        if name != "SecKeychainSetUserInteractionAllowed":
            return real(library, name, returns)

        def switch(on: bool) -> int:
            switched.append(on)
            return 0

        return switch

    monkeypatch.setattr(mac_keychain, "_function", function)
    monkeypatch.setattr(mac_keychain, "_unlocked", lambda: True)
    monkeypatch.setattr(mac_keychain, "_accounts", lambda api, service: ["mine", "theirs"])
    monkeypatch.setattr(mac_keychain, "_readable", lambda api, service, name: name == "mine")
    assert mac_keychain.accounts_to_ask("svc") == ["theirs"]
    assert switched == [False, True]
