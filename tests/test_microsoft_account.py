"""Desktop Microsoft sign-in with a real loopback redirect and simulated Microsoft endpoints."""

import asyncio
import base64
import hashlib
import json
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import roomkit_tools
import shiboken6
from PySide6.QtCore import QSettings

from roomkit_assistant import google_workspace
from roomkit_assistant import microsoft_account as ms
from roomkit_assistant import microsoft_graph as graph
from roomkit_assistant.account_config import microsoft_services
from roomkit_assistant.account_tools import AccountTools
from roomkit_assistant.secret_store import SecretStore, set_secret_store_for_tests
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.widgets.settings.integrations_page import IntegrationsPage

CLIENT = "12345678-1234-5678-aaaa-111111111111"


@pytest.fixture
def vault(monkeypatch):
    monkeypatch.delenv("ROOMKIT_MICROSOFT_CLIENT_ID", raising=False)
    values = {}
    backend = Mock()
    backend.get_password.side_effect = lambda service, name: values.get(name)
    backend.set_password.side_effect = lambda service, name, value: values.update({name: value})
    backend.delete_password.side_effect = lambda service, name: values.pop(name, None)
    set_secret_store_for_tests(SecretStore(keyring_backend=backend))
    return values


@pytest.fixture
async def oauth(monkeypatch, vault):
    data = SimpleNamespace(
        browser=[],
        requests=[],
        user={"id": "alice", "mail": "alice@example.com"},
        denied=False,
        client_error="",
        missing_scope=False,
        refreshes=0,
    )
    replies = []
    client = httpx.AsyncClient

    async def callback(params):
        url = params["redirect_uri"][0]
        assert url.startswith("http://localhost:") and url.endswith("/")
        async with client(trust_env=False) as browser:
            bad = await browser.get(url, params={"state": "invalid", "code": "wrong"})
            assert bad.status_code == 400
            response = {"state": params["state"][0]}
            if data.client_error == "browser":
                response.update(error="unauthorized_client", error_description="private detail")
            elif data.denied:
                response["error"] = "access_denied"
            else:
                response["code"] = "ok"
            good = await browser.get(url, params=response)
            assert good.status_code == 200

    def open_browser(url):
        parsed = urlsplit(url)
        assert parsed.hostname == "login.microsoftonline.com"
        assert parsed.path == "/common/oauth2/v2.0/authorize"
        params = parse_qs(parsed.query)
        assert params["client_id"] == [CLIENT]
        assert "client_secret" not in params
        data.browser.append(params)
        replies.append(asyncio.create_task(callback(params)))
        return True

    def respond(request):
        data.requests.append(request)
        if request.url.host == "login.microsoftonline.com":
            assert str(request.url) == "https://login.microsoftonline.com/common/oauth2/v2.0/token"
            if data.client_error == "token":
                return httpx.Response(
                    400,
                    json={"error": "unauthorized_client", "error_description": "private detail"},
                )
            params = parse_qs(request.content.decode())
            assert params["client_id"] == [CLIENT] and "client_secret" not in params
            if params["grant_type"] == ["authorization_code"]:
                query = data.browser[-1]
                assert params["code"] == ["ok"]
                assert query["redirect_uri"] == params["redirect_uri"]
                digest = hashlib.sha256(params["code_verifier"][0].encode()).digest()
                assert query["code_challenge"] == [
                    base64.urlsafe_b64encode(digest).decode().rstrip("=")
                ]
                assert query["code_challenge_method"] == ["S256"]
                assert query["scope"] == params["scope"]
            else:
                assert params["refresh_token"] == ["refresh-private"]
                data.refreshes += 1
            permissions = params["scope"][0].split()[1:]
            if data.missing_scope:
                permissions = ["User.Read"]
            return httpx.Response(
                200,
                json={
                    "access_token": "access-private",
                    "refresh_token": "refresh-rotated" if data.refreshes else "refresh-private",
                    "scope": " ".join("https://graph.microsoft.com/" + s for s in permissions),
                    "expires_in": 3600,
                },
            )
        assert request.url.host == "graph.microsoft.com"
        assert request.headers["Authorization"] == "Bearer access-private"
        assert request.method == "GET"
        if request.url.path == "/v1.0/me":
            return httpx.Response(200, json=data.user)
        if request.url.path.startswith("/v1.0/me/todo/"):
            # Some Graph deployments accept the ID-only probe but reject other selects.
            if request.url.params.get("$select") not in (None, "id"):
                return httpx.Response(400, json={"error": {"code": "invalidRequest"}})
            if request.url.path == "/v1.0/me/todo/lists":
                item = {"id": "L=", "displayName": "Suivi", "isOwner": True}
            else:
                assert request.url.path == "/v1.0/me/todo/lists/L=/tasks"
                item = {"id": "T", "title": "Appeler", "status": "notStarted", "body": "private"}
            return httpx.Response(200, json={"value": [item], "@odata.nextLink": "private-url"})
        assert request.url.params["$top"] == "1" and request.url.params["$select"] == "id"
        return httpx.Response(200, json={"value": [{"id": "private-sample"}]})

    def open_client(**options):
        assert options["follow_redirects"] is False
        return client(transport=httpx.MockTransport(respond), **options)

    monkeypatch.setattr(ms.webbrowser, "open", open_browser)
    monkeypatch.setattr(ms.httpx, "AsyncClient", open_client)
    yield data
    await asyncio.gather(*replies)


@pytest.mark.parametrize("write", [False, True])
async def test_todo_service_check_and_tools_work_when_graph_rejects_select(oauth, write):
    pytest.importorskip("roomkit_tools.accounts", exc_type=ModuleNotFoundError)
    selection = {"todo": write}
    account = await ms.connect(CLIENT, scopes=graph.requested_scopes(selection))
    configs = microsoft_services(account.id, selection)
    assert await graph.test_services(configs) == "Read verified · Microsoft To Do"
    manager = AccountTools(None)
    try:
        manager.install({"account_tools": configs}, pytest.fail)
        lists = await manager.call("microsoft_todo_list_task_lists", {})
        assert json.loads(lists) == {
            "result": [{"id": "L=", "displayName": "Suivi"}],
            "more_available": True,
        }
        tasks = await manager.call("microsoft_todo_list_tasks", {"list_id": "L="})
        assert json.loads(tasks) == {
            "result": [{"id": "T", "title": "Appeler", "status": "notStarted"}],
            "more_available": True,
        }
        assert [dict(r.url.params) for r in oauth.requests if "/todo/" in r.url.path] == [
            {"$top": "1"},
            {"$top": "20"},
            {"$top": "20"},
        ]
    finally:
        manager.close()


@pytest.mark.parametrize("source", ["browser", "token"])
async def test_client_error_explains_personal_account_settings(oauth, source):
    oauth.client_error = source
    with pytest.raises(ms.MicrosoftError, match="Personal Microsoft accounts") as exc:
        await ms.connect(CLIENT)
    assert "Application (client) ID" in str(exc.value)
    assert "private detail" not in str(exc.value)
    assert ms.current() is None
    assert all(req.url.host != "graph.microsoft.com" for req in oauth.requests)


async def test_identity_before_services_and_keyring_only(oauth):
    account = await ms.connect(CLIENT)
    assert oauth.browser[0]["scope"] == ["offline_access User.Read"]
    assert account.label == "alice@example.com" and not account.scopes
    assert "private" not in repr(account)
    assert await ms.verify(account.id) == account.label
    with pytest.raises(ms.MicrosoftError, match="Update Microsoft"):
        await ms.access_token(account.id, ("Mail.Read",))
    scopes = graph.requested_scopes({"mail": True, "calendar": False})
    oauth.user = {"id": "alice", "mail": None, "userPrincipalName": "work@example.com"}
    connected = await ms.connect(CLIENT, scopes=scopes, account_id=account.id)
    assert connected.label == "work@example.com"
    assert set(oauth.browser[-1]["scope"][0].split()) == {
        "offline_access",
        "User.Read",
        "Calendars.ReadBasic",
        "Mail.Read",
        "Mail.Send",
    }
    await ms.connect(CLIENT, scopes=("Calendars.ReadBasic",), account_id=account.id)
    with pytest.raises(ms.MicrosoftError, match="Update Microsoft"):
        await ms.access_token(account.id, ("Mail.Send",))
    await ms.connect(CLIENT, scopes=(), account_id=account.id)
    assert not ms.current().scopes and len(oauth.browser) == 2
    ms.disconnect()
    assert ms.current() is None
    with pytest.raises(ms.MicrosoftError):
        await ms.access_token(account.id)


async def test_consent_cannot_change_users_or_partially_apply(oauth):
    account = await ms.connect(CLIENT)
    for case in ("denied", "incomplete", "other-user"):
        oauth.denied = case == "denied"
        oauth.missing_scope = case == "incomplete"
        if case == "other-user":
            oauth.user["id"] = "bob"
        with pytest.raises(ms.MicrosoftError):
            await ms.connect(CLIENT, account_id=account.id, scopes=("Files.Read",))
        assert ms.current() == account


async def test_concurrent_refresh_rotates_once_and_disconnect_wins(oauth, monkeypatch):
    account = await ms.connect(CLIENT)
    expired = replace(account, expires=time.time() - 10)
    ms._save(expired)
    await asyncio.gather(*(ms.access_token(account.id) for _ in range(5)))
    assert oauth.refreshes == 1 and ms.current().refresh == "refresh-rotated"
    ms._save(expired)

    async def exchange(*args, **kwargs):
        ms.disconnect()
        return "new-token", "refresh", time.time() + 3600

    async def identity(token):
        return account.subject, account.label

    monkeypatch.setattr(ms, "_exchange", exchange)
    monkeypatch.setattr(ms, "_identity", identity)
    with pytest.raises(ms.MicrosoftError):
        await ms.access_token(account.id)
    assert ms.current() is None


async def test_no_browser_for_missing_keyring_or_invalid_id(monkeypatch):
    monkeypatch.setattr(ms.webbrowser, "open", lambda url: pytest.fail("Unexpected sign-in"))
    with pytest.raises(ms.MicrosoftError, match="keyring"):
        await ms.connect(CLIENT)
    with pytest.raises(ms.MicrosoftError, match="ID"):
        await ms.connect("https://invalid.example/client")


async def test_settings_preserve_google_and_manual_servers(qapp, oauth):
    original = [
        {"id": "local", "command": "test"},
        *google_workspace.servers("account", {"calendar": False}),
    ]
    page = IntegrationsPage({"mcp_servers": json.dumps(original)})
    reopened = None
    try:
        page.tabs.bar.setCurrentIndex(0)
        page.account_tabs.bar.setCurrentIndex(1)
        view = page.microsoft
        assert not view._selection() and view.services.isHidden()
        view.client_id.setText(CLIENT)
        await view._run("connect", None, {})
        view.refresh()
        assert view.identity.text() == "alice@example.com"
        assert view.client_id.isHidden()
        assert json.loads(page.get_settings()["mcp_servers"]) == original
        view.choices["mail"].setCurrentIndex(2)
        view.choices["calendar"].setCurrentIndex(1)
        await view._run("apply", None, view._selection())
        if hasattr(roomkit_tools, "MicrosoftGraph"):
            assert "verified" in await view._run("test", None, {})
        else:
            with pytest.raises(ms.MicrosoftError, match="roomkit-tools"):
                await view._run("test", None, {})
        save_settings(page.get_settings())
        assert json.loads(QSettings().value("room/mcp_servers")) == original
        raw = QSettings().value("room/account_tools")
        assert not any(s in raw for s in ("private", "alice@", CLIENT))
        reopened = IntegrationsPage(load_settings())
        reopened.tabs.bar.setCurrentIndex(0)
        reopened.account_tabs.bar.setCurrentIndex(1)
        assert reopened.microsoft._selection() == {"mail": True, "calendar": False}
        assert len(reopened.mcp._servers) == 1
        reopened.microsoft._disconnect()
        assert [s["id"] for s in json.loads(reopened.get_settings()["mcp_servers"])] == [
            s["id"] for s in original
        ]
        assert not ms.current()
    finally:
        shiboken6.delete(page)
        if reopened is not None:
            shiboken6.delete(reopened)


async def test_preconfigured_sign_in_can_be_cancelled(qapp, vault, monkeypatch):
    from roomkit_assistant.widgets.settings.panel import SettingsPanel

    monkeypatch.setenv("ROOMKIT_MICROSOFT_CLIENT_ID", CLIENT)
    opened = asyncio.get_running_loop().create_future()

    def open_browser(url):
        opened.set_result(url)
        return True

    monkeypatch.setattr(ms.webbrowser, "open", open_browser)
    panel = SettingsPanel()
    try:
        integrations = panel.page("integrations")
        integrations.tabs.bar.setCurrentIndex(0)
        integrations.account_tabs.bar.setCurrentIndex(1)
        page = integrations.microsoft
        assert page.setup.isHidden() and page.client_id.isHidden()
        page.sign_in.click()
        task = page._task
        url = await asyncio.wait_for(opened, 3)
        port = urlsplit(parse_qs(urlsplit(url).query)["redirect_uri"][0]).port
        panel.reject()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(OSError):
            await asyncio.open_connection("127.0.0.1", port)
        assert not ms.current()
    finally:
        shiboken6.delete(panel)


async def test_one_click_preconfigured_account_then_calendar_only(qapp, oauth, monkeypatch):
    monkeypatch.setenv("ROOMKIT_MICROSOFT_CLIENT_ID", CLIENT)
    page = IntegrationsPage({})

    async def finish(button):
        button.click()
        task = view._task
        assert task and not view.cancel.isHidden()
        await asyncio.wait_for(task, 3)
        await asyncio.sleep(0)
        assert view._task is None and view.cancel.isHidden()

    try:
        page.tabs.bar.setCurrentIndex(0)
        page.account_tabs.bar.setCurrentIndex(1)
        view = page.microsoft
        await finish(view.sign_in)
        assert view.identity.text() == "alice@example.com"
        assert all(choice.currentIndex() == 0 for choice in view.choices.values())
        assert not view.test.isEnabled()
        await finish(view.verify)
        assert "Verified by Microsoft" in view.status.text()
        view.choices["calendar"].setCurrentIndex(1)
        assert not view.test.isEnabled()
        await finish(view.apply)
        assert view.test.isEnabled()
        assert oauth.browser[-1]["scope"] == ["offline_access User.Read Calendars.ReadBasic"]
        if hasattr(roomkit_tools, "MicrosoftGraph"):
            await finish(view.test)
            assert "Read verified" in view.service_status.text()
            assert "private-sample" not in view.service_status.text()
            assert oauth.requests[-1].url.path == "/v1.0/me/calendar/calendarView"
        else:
            with pytest.raises(ms.MicrosoftError, match="roomkit-tools"):
                await finish(view.test)
            assert "roomkit-tools" in view.service_status.text()
        view.choices["calendar"].setCurrentIndex(0)
        await finish(view.apply)
        assert not view.connections and not ms.current().scopes and len(oauth.browser) == 2
        view.sign_out.click()
        assert not ms.current() and view.services.isHidden()
    finally:
        shiboken6.delete(page)
