"""Google sign-in is independent of the selected Workspace services."""

import asyncio
import base64
import hashlib
import json
import time
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import shiboken6
from PySide6.QtCore import QSettings

from roomkit_assistant import google_account as google
from roomkit_assistant import google_workspace as workspace
from roomkit_assistant.mcp_auth import clear_oauth_tokens
from roomkit_assistant.secret_store import SecretStore, set_secret_store_for_tests
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.widgets.settings.integrations_page import IntegrationsPage
from roomkit_assistant.workspace_client import WorkspaceClient, manual_authorized


class Keyring:
    def __init__(self):
        self.values = {}

    def get_password(self, service, name):
        return self.values.get(name)

    def set_password(self, service, name, value):
        self.values[name] = value

    def delete_password(self, service, name):
        self.values.pop(name, None)


@pytest.fixture
def vault():
    backend = Keyring()
    set_secret_store_for_tests(SecretStore(keyring_backend=backend))
    return backend


CLIENT = google.DesktopClient("desktop", "desktop-secret")


def account(scopes=()):
    return google.Account(
        "connection",
        "person",
        "user@example.com",
        CLIENT,
        scopes,
        time.time() + 800,
        "private-access",
        "private-refresh",
    )


@pytest.fixture
def oauth(vault, monkeypatch):
    """The browser hits the real loopback callback. No Google network or account."""
    browser = []
    answers = []
    calls = []

    async def redirect(params):
        url = params["redirect_uri"][0]
        assert url.startswith("http://127.0.0.1:") and url.endswith("/")
        async with httpx.AsyncClient(trust_env=False) as client:
            bad = await client.get(url, params={"state": "wrong", "code": "bad"})
            assert bad.status_code == 400
            ok = await client.get(url, params={"state": params["state"][0], "code": "yes"})
            assert ok.status_code == 200

    def open_url(url):
        parsed = urlsplit(url)
        assert parsed.hostname == "accounts.google.com"
        query = parse_qs(parsed.query)
        browser.append(query)
        answers.append(asyncio.create_task(redirect(query)))
        return True

    async def respond(url, *, data=None, bearer=""):
        calls.append(url)
        if data is not None:
            assert url == "https://oauth2.googleapis.com/token"
            assert data["client_secret"] == CLIENT.secret
            assert data["code"] == "yes"
            digest = hashlib.sha256(data["code_verifier"].encode()).digest()
            challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
            assert browser[-1]["code_challenge"] == [challenge]
            assert browser[-1]["code_challenge_method"] == ["S256"]
            return {
                "scope": browser[-1]["scope"][0].replace("email", google._EMAIL),
                "expires_in": 3600,
                "access_token": "private-access",
                "refresh_token": "private-refresh",
            }
        assert bearer == "private-access"
        return {"sub": "person", "email": "user@example.com", "email_verified": True}

    monkeypatch.setattr(google.webbrowser, "open", open_url)
    monkeypatch.setattr(google, "_request", respond)
    return browser, answers, calls


async def test_identity_first_then_explicit_service_consent_and_disconnect(oauth):
    browser, answers, calls = oauth
    user = await asyncio.wait_for(google.connect(CLIENT), 3)
    assert browser[0]["scope"] == ["openid email"]
    assert browser[0]["access_type"] == ["offline"]
    assert await google.verify(user.id) == "user@example.com"
    assert calls == [google._EXCHANGE_URL, google._USERINFO, google._USERINFO]
    scopes = workspace.requested_scopes({"calendar": False})
    with pytest.raises(google.GoogleError, match="Update access"):
        await google.access_token(user.id, scopes)
    authorized = await google.connect(CLIENT, scopes=scopes, account_id=user.id)
    await asyncio.gather(*answers)
    assert browser[1]["login_hint"] == ["person"]
    assert set(browser[1]["scope"][0].split()) == {"openid", "email", *scopes}
    assert authorized.id == user.id and authorized.scopes == scopes
    assert google.current() == authorized
    assert await google.access_token(user.id, scopes) == "private-access"
    assert "private-access" not in repr(authorized)
    assert not QSettings().allKeys()
    google.disconnect()
    assert not google.current()
    with pytest.raises(google.GoogleError):
        await google.access_token(user.id)


async def test_other_user_and_missing_consent_keep_original_grant(oauth, monkeypatch):
    original = account()
    google._save(original)

    async def swapped(token):
        return "different", "different@example.com"

    monkeypatch.setattr(google, "_identity", swapped)
    with pytest.raises(google.GoogleError, match="original"):
        await google.connect(CLIENT, account_id=original.id)
    assert google.current() == original
    with pytest.raises(google.GoogleError, match="declined"):
        google._token(
            {"access_token": "a", "refresh_token": "r", "expires_in": 5, "scope": "openid email"},
            ("missing",),
        )
    await asyncio.gather(*oauth[1])


async def test_one_refresh_across_services_keeps_refresh_token(vault, monkeypatch):
    user = replace(account(), expires=10)
    google._save(user)
    calls = []

    async def exchange(client, **params):
        calls.append(params)
        await asyncio.sleep(0)
        return {"access_token": "fresh", "expires_in": 3600}

    monkeypatch.setattr(google, "_exchange", exchange)
    assert await asyncio.gather(*(google.access_token(user.id) for _ in range(9))) == ["fresh"] * 9
    assert calls == [dict(grant_type="refresh_token", refresh_token=user.refresh)]
    assert google.current().refresh == user.refresh


async def test_refresh_cannot_restore_disconnected_account(vault, monkeypatch):
    user = replace(account(), expires=0)
    google._save(user)

    async def exchange(client, **params):
        google.disconnect()
        return {"access_token": "fresh", "expires_in": 3600}

    monkeypatch.setattr(google, "_exchange", exchange)
    with pytest.raises(google.GoogleError):
        await google.access_token(user.id)
    assert google.current() is None


def test_failed_keyring_never_falls_back_to_plain_settings():
    with pytest.raises(google.GoogleError, match="keyring"):
        google._save(account())
    assert not QSettings().allKeys()


def test_web_client_is_not_a_desktop_client(tmp_path):
    path = tmp_path / "web.json"
    path.write_text('{"web":{"client_id":"example","client_secret":"s"}}')
    with pytest.raises(google.GoogleError, match="Desktop"):
        google.DesktopClient.load(path)


async def test_account_page_roundtrip_and_disconnect(qapp, oauth, tmp_path):
    path = tmp_path / "oauth.json"
    path.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": CLIENT.client_id,
                    "client_secret": CLIENT.secret,
                    "token_uri": "https://invalid.example",
                }
            }
        )
    )
    page = IntegrationsPage({"mcp_servers": '[{"id":"my","name":"other","command":"python"}]'})
    other = None
    try:
        page.tabs.bar.setCurrentIndex(7)
        view = page.accounts
        assert not view._selection()
        await view._run("connect", path, {})
        view.refresh()
        assert view.identity.text() == "user@example.com"
        assert len(json.loads(page.get_settings()["mcp_servers"])) == 1
        view.choices["calendar"].setCurrentIndex(1)
        view.choices["gmail"].setCurrentIndex(2)
        await view._run("apply", None, view._selection())
        save_settings(page.get_settings())
        raw = QSettings().value("room/mcp_servers")
        assert not any(x in raw for x in ("private-", "desktop-secret", "user@example.com"))
        other = IntegrationsPage(load_settings())
        other.tabs.bar.setCurrentIndex(7)
        assert other.accounts._selection() == {"calendar": False, "gmail": True}
        assert len(other.mcp._servers) == 1
        assert len(json.loads(other.get_settings()["mcp_servers"])) == 3
        other.accounts._disconnect()
        assert [x["id"] for x in json.loads(other.get_settings()["mcp_servers"])] == ["my"]
        assert not google.current()
        await asyncio.gather(*oauth[1])
    finally:
        shiboken6.delete(page)
        if other is not None:
            shiboken6.delete(other)


async def test_manual_google_oauth_bypasses_get_and_is_resource_bound(qapp, oauth):
    from roomkit_assistant.widgets.settings.mcp_page import _MCPPage

    page = _MCPPage({})
    url = workspace.endpoint("calendar") + "self"
    try:
        await page._run_oauth_flow(
            "manual", url, client_id=CLIENT.client_id, client_secret=CLIENT.secret
        )
        await asyncio.gather(*oauth[1])
        assert page._oauth_outcomes[("manual", url)][1]
        assert manual_authorized("manual", url)
        assert google.current() is None
        cfg = dict(
            id="manual",
            transport="streamable_http",
            url=url,
            auth="oauth2",
            oauth_client_id=CLIENT.client_id,
        )
        client = WorkspaceClient(cfg)
        assert not client.extended
        assert (await client._headers())["Authorization"] == "Bearer private-access"
        with pytest.raises(google.GoogleError):
            WorkspaceClient({**cfg, "url": workspace.endpoint("gmail")})
        clear_oauth_tokens("manual")
        assert not manual_authorized("manual", url)
    finally:
        shiboken6.delete(page)


async def test_closed_settings_cancel_a_pending_desktop_signin(vault, qapp, monkeypatch, tmp_path):
    from roomkit_assistant.widgets.settings.panel import SettingsPanel

    path = tmp_path / "oauth.json"
    path.write_text(
        json.dumps({"installed": {"client_id": CLIENT.client_id, "client_secret": CLIENT.secret}})
    )
    opened = asyncio.get_running_loop().create_future()

    def open_browser(url):
        opened.set_result(url)
        return True

    monkeypatch.setattr(google.webbrowser, "open", open_browser)
    panel = SettingsPanel()
    try:
        page = panel.page("integrations").accounts
        page._start("connect", path)
        task = page._task
        url = await asyncio.wait_for(opened, 3)
        redirect = urlsplit(parse_qs(urlsplit(url).query)["redirect_uri"][0])
        panel.reject()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not google.current()
        with pytest.raises(OSError):
            await asyncio.open_connection(redirect.hostname, redirect.port)
    finally:
        shiboken6.delete(panel)
