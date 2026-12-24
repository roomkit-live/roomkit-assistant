"""Long secrets in a keyring whose entries are as short as Windows' own."""

import json

import pytest
from PySide6.QtCore import QSettings

from roomkit_assistant import secret_store
from roomkit_assistant.secret_store import SecretStore
from roomkit_assistant.split_keyring import LIMIT, IncompleteSecretError, SplitKeyring

SVC, WHO = "svc", "ns:google_account"


class WindowsKeyring:
    """An entry holds 2560 bytes of UTF-16; one more and CredWrite fails."""

    def __init__(self):
        self.values = {}
        self.writes_left = 10_000

    def get_password(self, service, account):
        return self.values.get((service, account))

    def set_password(self, service, account, value):
        if len(value.encode("utf-16-le", "surrogatepass")) > 2560:
            raise OSError(1783, "CredWrite", "The stub received bad data")
        if not self.writes_left:
            raise OSError(8, "CredWrite", "Not enough memory")
        self.writes_left -= 1
        self.values[(service, account)] = value

    def delete_password(self, service, account):
        if (service, account) not in self.values:
            raise KeyError(account)
        del self.values[(service, account)]


@pytest.mark.parametrize(
    "value",
    ["", "short", "x" * LIMIT, "x" * (LIMIT + 1), "é" * 4000, "a" + "🔑" * 2000, "roomkit-split:"],
    ids=["empty", "short", "limit", "over", "accents", "pairs", "mark"],
)
def test_a_value_of_any_length_comes_back_whole(value):
    windows = WindowsKeyring()
    keyring = SplitKeyring(windows)
    keyring.set_password(SVC, WHO, value)
    assert keyring.get_password(SVC, WHO) == value
    keyring.delete_password(SVC, WHO)
    assert keyring.get_password(SVC, WHO) is None and not windows.values


def test_a_value_that_fits_is_the_entry_itself():
    windows = WindowsKeyring()
    keyring = SplitKeyring(windows)
    keyring.set_password(SVC, WHO, "sk-test")
    assert windows.values == {(SVC, WHO): "sk-test"}
    windows.values[(SVC, WHO)] = "saved by an earlier version"
    assert keyring.get_password(SVC, WHO) == "saved by an earlier version"


def test_a_new_value_leaves_no_part_of_the_old_one():
    windows = WindowsKeyring()
    keyring = SplitKeyring(windows)
    for size, entries in ((9000, 9), (3000, 4), (3000, 4), (12000, 11), (10, 1)):
        value = f"{size}-".ljust(size, "k")
        keyring.set_password(SVC, WHO, value)
        assert keyring.get_password(SVC, WHO) == value and len(windows.values) == entries


@pytest.mark.parametrize("writes", range(4))
def test_a_refused_write_keeps_the_value_saved_before(writes):
    windows = WindowsKeyring()
    keyring = SplitKeyring(windows)
    keyring.set_password(SVC, WHO, "old" * 1000)
    before = dict(windows.values)
    windows.writes_left = writes  # three parts, then the main entry
    with pytest.raises(OSError):
        keyring.set_password(SVC, WHO, "new" * 1000)
    assert windows.values == before and keyring.get_password(SVC, WHO) == "old" * 1000


def test_what_an_interrupted_write_left_goes_with_the_next_one():
    windows = WindowsKeyring()
    keyring = SplitKeyring(windows)
    keyring.set_password(SVC, WHO, "old" * 1000)
    for index in range(7):  # the app was killed before the main entry
        windows.values[(SVC, f"{WHO}#b{index}")] = "half"
    assert keyring.get_password(SVC, WHO) == "old" * 1000
    keyring.set_password(SVC, WHO, "new" * 1000)
    assert keyring.get_password(SVC, WHO) == "new" * 1000 and len(windows.values) == 4


def test_a_missing_part_is_refused_not_returned_and_can_be_replaced():
    windows = WindowsKeyring()
    store = SecretStore(service=SVC, namespace="ns", keyring_backend=SplitKeyring(windows))
    account = json.dumps({"refresh_token": "r" * 3000})
    store.write_private("google_account", account)
    assert store.read_private("google_account") == account
    del windows.values[(SVC, f"{WHO}#a1")]
    with pytest.raises(IncompleteSecretError):
        SplitKeyring(windows).get_password(SVC, WHO)
    with pytest.raises(RuntimeError, match="Save it again"):
        store.read_private("google_account")
    store.write_private("google_account", account)
    assert store.read_private("google_account") == account
    store.write_private("google_account", None)
    assert store.read_private("google_account") is None and not windows.values


def test_long_tokens_stay_out_of_the_settings():
    windows = WindowsKeyring()
    token = "t" * 5000
    direct = SecretStore(service=SVC, namespace="ns", keyring_backend=windows)
    direct.set_secret("mcp_oauth:id:tokens", token)
    assert not direct.is_secure  # what happened before: a copy in the settings
    store = SecretStore(service=SVC, namespace="ns", keyring_backend=SplitKeyring(windows))
    # The copy an earlier version left moves to the keyring when it is read.
    assert store.get_secret("mcp_oauth:id:tokens") == token
    assert store.is_secure and token not in map(str, map(QSettings().value, QSettings().allKeys()))
    assert store.get_secret("mcp_oauth:id:tokens") == token


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_only_windows_splits(monkeypatch, platform):
    monkeypatch.undo()  # conftest replaces the loader; nothing here reaches the keyring
    monkeypatch.setattr(secret_store.sys, "platform", platform)
    assert isinstance(secret_store._load_keyring(), SplitKeyring) is (platform == "win32")
