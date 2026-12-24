"""Tests for the OS-keyring secret store facade."""

import pytest
from keyring.errors import KeyringLocked, NoKeyringError, PasswordDeleteError, PasswordSetError
from PySide6.QtCore import QSettings

from roomkit_assistant import mac_keychain
from roomkit_assistant.secret_store import (
    SecretStore,
    get_secret_store,
    reset_secret_store_for_tests,
)


class _FakeKeyring:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        if self.fail:
            raise RuntimeError("backend unavailable")
        return self.values.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        if self.fail:
            raise RuntimeError("backend unavailable")
        self.values[(service, account)] = value

    def delete_password(self, service: str, account: str) -> None:
        if self.fail:
            raise RuntimeError("backend unavailable")
        self.values.pop((service, account), None)


@pytest.fixture(autouse=True)
def reset_default_store():
    reset_secret_store_for_tests()
    yield
    reset_secret_store_for_tests()


def test_keyring_backend_round_trip():
    keyring = _FakeKeyring()
    store = SecretStore(service="svc", namespace="ns", keyring_backend=keyring)

    store.set_secret("openai_api_key", "sk-test")

    assert store.backend_name == "keyring"
    assert store.is_secure is True
    assert store.get_secret("openai_api_key") == "sk-test"
    assert keyring.values == {("svc", "ns:openai_api_key"): "sk-test"}


def test_delete_removes_keyring_and_fallback_values():
    keyring = _FakeKeyring()
    store = SecretStore(service="svc", namespace="ns", keyring_backend=keyring)
    fallback_store = SecretStore(service="svc", namespace="ns", keyring_backend=None)
    fallback_store.set_secret("token", "fallback-copy")
    store.set_secret("token", "secure-copy")

    store.delete_secret("token")

    assert store.get_secret("token") == ""
    assert fallback_store.get_secret("token") == ""
    assert keyring.values == {}


def test_qsettings_fallback_when_keyring_is_unavailable():
    store = SecretStore(service="svc", namespace="ns", keyring_backend=None)

    store.set_secret("api/key with odd chars", "secret")

    assert store.backend_name == "qsettings"
    assert store.is_secure is False
    assert store.fallback_reason == "keyring package is unavailable"
    assert store.get_secret("api/key with odd chars") == "secret"
    assert store.get_secret("missing", default="fallback") == "fallback"


def test_qsettings_fallback_survives_new_store_instance():
    first = SecretStore(service="svc", namespace="ns", keyring_backend=None)
    first.set_secret("oauth/server/tokens", '{"access_token":"x"}')

    second = SecretStore(service="svc", namespace="ns", keyring_backend=None)

    assert second.get_secret("oauth/server/tokens") == '{"access_token":"x"}'


def test_keyring_failure_falls_back_to_qsettings():
    store = SecretStore(service="svc", namespace="ns", keyring_backend=_FakeKeyring(fail=True))

    store.set_secret("token", "value")

    assert store.backend_name == "qsettings"
    assert "RuntimeError" in str(store.fallback_reason)
    assert store.get_secret("token") == "value"


def test_successful_keyring_write_removes_stale_fallback():
    fallback_store = SecretStore(service="svc", namespace="ns", keyring_backend=None)
    fallback_store.set_secret("token", "old")

    store = SecretStore(service="svc", namespace="ns", keyring_backend=_FakeKeyring())
    store.set_secret("token", "new")

    assert store.get_secret("token") == "new"
    assert fallback_store.get_secret("token") == ""


def test_a_value_written_while_the_keyring_was_locked_is_not_reverted():
    keyring = _FakeKeyring()
    store = SecretStore(service="svc", namespace="ns", keyring_backend=keyring)
    store.set_secret("token", "old")

    keyring.fail = True  # locked Secret Service: the new value goes to QSettings
    store.set_secret("token", "new")
    keyring.fail = False  # unlocked again; the keyring still holds "old"

    assert store.get_secret("token") == "new"
    # Next start: the fallback copy is moved into the keyring and dropped.
    restarted = SecretStore(service="svc", namespace="ns", keyring_backend=keyring)
    assert restarted.get_secret("token") == "new"
    assert keyring.values == {("svc", "ns:token"): "new"}
    assert not [k for k in QSettings().allKeys() if k.startswith("room/secrets")]


def test_a_fallback_copy_is_not_migrated_while_the_keyring_still_fails():
    keyring = _FakeKeyring(fail=True)
    store = SecretStore(service="svc", namespace="ns", keyring_backend=keyring)
    store.set_secret("token", "value")
    calls = []
    keyring.set_password = lambda *args: calls.append(args)

    assert store.get_secret("token") == "value"
    assert calls == []


def test_default_store_is_singleton():
    first = get_secret_store()
    second = get_secret_store()

    assert first is second


def test_fallback_keys_do_not_expose_secret_names():
    store = SecretStore(service="svc", namespace="ns", keyring_backend=None)
    store.set_secret("openai_api_key", "secret")

    keys = QSettings().allKeys()

    assert keys
    assert all("openai_api_key" not in key for key in keys)


class _RefusingKeyring(_FakeKeyring):
    """macOS when the user answers Deny: the item is there, reading it fails."""

    def __init__(self) -> None:
        super().__init__()
        self.refuse_reads = False

    def get_password(self, service: str, account: str) -> str | None:
        if self.refuse_reads:
            raise RuntimeError("User canceled the operation (-128)")
        return super().get_password(service, account)


def test_a_key_the_keychain_refused_to_read_is_not_deleted_by_saving_settings(monkeypatch):
    from roomkit_assistant import secret_store
    from roomkit_assistant.settings import load_settings, save_settings

    keyring = _RefusingKeyring()
    secret_store.set_secret_store_for_tests(SecretStore(keyring_backend=keyring))
    save_settings({"openai_api_key": "sk-kept"})
    keyring.refuse_reads = True
    secret_store.set_secret_store_for_tests(SecretStore(keyring_backend=keyring))

    settings = load_settings()
    assert settings["openai_api_key"] == ""  # what Settings shows
    save_settings(settings)  # Settings saved without touching the key

    keyring.refuse_reads = False
    secret_store.set_secret_store_for_tests(SecretStore(keyring_backend=keyring))
    assert load_settings()["openai_api_key"] == "sk-kept"


def test_an_mcp_servers_secret_the_keychain_refused_to_read_is_kept():
    import json

    from roomkit_assistant import secret_store
    from roomkit_assistant.settings import load_settings, save_settings

    keyring = _RefusingKeyring()
    secret_store.set_secret_store_for_tests(SecretStore(keyring_backend=keyring))
    server = {"id": "s1", "name": "Spotify", "command": "uvx", "env": "SPOTIFY_CLIENT_SECRET=abc"}
    server["headers"] = ""
    save_settings({"mcp_servers": json.dumps([server])})
    keyring.refuse_reads = True
    secret_store.set_secret_store_for_tests(SecretStore(keyring_backend=keyring))

    save_settings(load_settings())

    keyring.refuse_reads = False
    secret_store.set_secret_store_for_tests(SecretStore(keyring_backend=keyring))
    (loaded,) = json.loads(load_settings()["mcp_servers"])
    assert loaded["env"] == "SPOTIFY_CLIENT_SECRET=abc"


def test_a_key_refused_then_typed_again_is_saved():
    keyring = _RefusingKeyring()
    SecretStore(keyring_backend=keyring).set_secret("openai_api_key", "sk-old")
    keyring.refuse_reads = True
    store = SecretStore(keyring_backend=keyring)
    assert store.get_secret("openai_api_key") == ""

    store.set_secret("openai_api_key", "sk-new")
    store.delete_secret("openai_api_key")  # cleared on purpose, after it was written

    keyring.refuse_reads = False
    assert SecretStore(keyring_backend=keyring).get_secret("openai_api_key") == ""


class _OtherAppsKeyring(_FakeKeyring):
    """macOS, for entries another copy of the app saved: python-keyring deletes
    an entry to replace it, which macOS allows only to the app that made it."""

    def _refuse(self, error: type[Exception], service: str, account: str) -> None:
        if (service, account) in self.values:
            raise error("(-25244, 'Unknown Error')") from OSError(-25244, "Unknown Error")

    def set_password(self, service: str, account: str, value: str) -> None:
        self._refuse(PasswordSetError, service, account)
        super().set_password(service, account, value)

    def delete_password(self, service: str, account: str) -> None:
        self._refuse(PasswordDeleteError, service, account)
        raise PasswordDeleteError("not found") from OSError(-25300, "Item not found")


@pytest.fixture
def other_app(monkeypatch):
    """A store over another app's entries, with the keychain calls that may change them."""
    keyring = _OtherAppsKeyring()

    def update(service: str, account: str, value: str) -> bool:
        assert (service, account) in keyring.values
        assert value, "macOS answers yes to an empty value and keeps the old one"
        keyring.values[(service, account)] = value
        return True

    def delete(service: str, account: str) -> bool:
        return keyring.values.pop((service, account), None) is not None

    monkeypatch.setattr(mac_keychain, "update", update)
    monkeypatch.setattr(mac_keychain, "delete", delete)
    return SecretStore(service="svc", namespace="ns", keyring_backend=keyring)


def test_an_entry_another_app_saved_is_updated_in_place(other_app):
    other_app.set_secret("token", "old")
    other_app.set_secret("token", "new")

    assert other_app.get_secret("token") == "new"
    assert other_app.is_secure
    assert not QSettings().allKeys()

    other_app.set_secret("token", "")
    assert other_app.get_secret("token", "none") == "none"
    other_app.set_secret("token", "again")
    other_app.delete_secret("token")
    assert other_app._keyring.values == {}
    assert not QSettings().allKeys()


def test_a_private_entry_another_app_saved_can_be_changed_removed_and_saved_again(other_app):
    for value in ("first", "second"):
        other_app.write_private("account", value)
        assert other_app.read_private("account") == value
    other_app.write_private("account", None)
    assert other_app.read_private("account") is None
    other_app.write_private("account", "third")
    assert other_app.read_private("account") == "third"
    other_app.write_private("never saved", None)


def test_a_refused_private_change_says_and_logs_why(other_app, monkeypatch, caplog):
    other_app.write_private("account", "kept")
    monkeypatch.setattr(mac_keychain, "update", lambda *args: False)
    monkeypatch.setattr(mac_keychain, "delete", lambda *args: False)

    for value in ("private-new", None):
        caplog.clear()
        with pytest.raises(RuntimeError, match="-25244") as refused:
            other_app.write_private("account", value)
        assert "Unlock" not in str(refused.value)
        assert "-25244" in caplog.text and "account" in caplog.text
        assert "private-new" not in caplog.text + str(refused.value)
    assert other_app.read_private("account") == "kept"


@pytest.mark.parametrize(
    ("error", "advice"),
    [(KeyringLocked, "Unlock your system keyring"), (NoKeyringError, "No system keyring")],
)
def test_a_locked_or_missing_keyring_is_told_apart(error, advice):
    keyring = _FakeKeyring()

    def refuse(*args):
        raise error("details")

    keyring.set_password = refuse
    with pytest.raises(RuntimeError, match=advice):
        SecretStore(keyring_backend=keyring).write_private("account", "value")
    with pytest.raises(RuntimeError, match="No system keyring"):
        SecretStore(keyring_backend=None).write_private("account", "value")


def test_only_another_apps_entry_is_changed_around_keyring(monkeypatch):
    monkeypatch.setattr(mac_keychain, "update", lambda *args: pytest.fail("updated"))
    monkeypatch.setattr(mac_keychain, "delete", lambda *args: pytest.fail("deleted"))
    store = SecretStore(keyring_backend=_FakeKeyring(fail=True))
    store.set_secret("token", "value")
    store.delete_secret("token")
    assert not store.is_secure


_SAVED = "settings:openai_api_key"


class _AskingKeyring(_FakeKeyring):
    """macOS, for entries another copy of the app saved: every read asks the user."""

    def __init__(self) -> None:
        super().__init__()
        self.asked: list[str] = []
        self.answer = 0  # the status macOS returns: 0 for Allow, once

    def get_password(self, service: str, account: str) -> str | None:
        if (service, account) not in self.values:
            return None
        self.asked.append(account.removeprefix("roomkit-assistant:"))
        if self.answer:
            raise KeyringLocked("refused") from OSError(self.answer, "Keychain Access Denied")
        return super().get_password(service, account)


@pytest.fixture
def asking():
    keyring = _AskingKeyring()
    SecretStore(keyring_backend=keyring).set_secret(_SAVED, "sk-saved")
    return keyring


@pytest.mark.parametrize("denied", [-128, -25293])
def test_a_key_the_user_denied_is_asked_for_again_at_the_next_start_only(asking, denied):
    from roomkit_assistant import secret_store
    from roomkit_assistant.settings import load_settings

    asking.answer = denied
    store = SecretStore(keyring_backend=asking)
    secret_store.set_secret_store_for_tests(store)
    for _ in range(3):  # the start of the app alone reads the settings more often
        assert load_settings()["openai_api_key"] == ""
    assert asking.asked == [_SAVED]
    assert store.refused_reads

    asking.answer = 0
    restarted = SecretStore(keyring_backend=asking)
    assert restarted.get_secret(_SAVED) == "sk-saved"


def test_a_key_the_user_allowed_once_is_read_once(asking):
    from roomkit_assistant import secret_store
    from roomkit_assistant.settings import load_settings, save_settings

    secret_store.set_secret_store_for_tests(SecretStore(keyring_backend=asking))
    for _ in range(3):
        assert load_settings()["openai_api_key"] == "sk-saved"
    save_settings({"openai_api_key": "sk-new"})
    assert load_settings()["openai_api_key"] == "sk-new"
    save_settings({"openai_api_key": ""})
    assert load_settings()["openai_api_key"] == ""
    assert asking.asked == [_SAVED]


def test_a_token_another_copy_may_renew_is_read_again(asking):
    store = SecretStore(keyring_backend=asking)
    assert store.get_secret(_SAVED) == "sk-saved"
    SecretStore(keyring_backend=asking).set_secret(_SAVED, "renewed")
    assert store.get_secret(_SAVED) == "renewed"


def test_a_locked_keyring_is_read_again_once_unlocked():
    keyring = _FakeKeyring()
    SecretStore(keyring_backend=keyring).set_secret("token", "value")
    keyring.fail = True
    store = SecretStore(keyring_backend=keyring)
    assert store.get_secret("token", remember=True) == ""
    keyring.fail = False
    assert store.get_secret("token", remember=True) == "value"


def test_an_account_the_user_denied_can_be_connected_again_or_removed(asking):
    store = SecretStore(keyring_backend=asking)
    asking.answer = -128
    for _ in range(2):
        with pytest.raises(RuntimeError):
            store.read_private(_SAVED)
    assert asking.asked == [_SAVED]

    asking.answer = 0
    store.write_private(_SAVED, "connected")
    assert store.read_private(_SAVED) == "connected"

    asking.answer = -128
    with pytest.raises(RuntimeError):
        store.read_private(_SAVED)
    store.write_private(_SAVED, None)
    assert store.read_private(_SAVED) is None
