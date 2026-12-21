"""Microsoft public desktop client using delegated Graph permissions and PKCE."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
import webbrowser
from dataclasses import asdict, dataclass, field, replace
from urllib.parse import urlencode
from uuid import UUID

import httpx

from roomkit_assistant.account_config import GRAPH as GRAPH
from roomkit_assistant.oauth_callback import (
    LocalOAuthCallbackServer,
    OAuthCallbackError,
    pkce_pair,
)
from roomkit_assistant.secret_store import get_secret_store

ACCOUNT_KEY = "microsoft:account"
_AUTHORITY = "https://login.microsoftonline.com/common/oauth2/v2.0"
_LOCK = asyncio.Lock()
_CLIENT_HELP = (
    "Check the Application (client) ID in Entra. For personal accounts, select "
    "“Any Entra ID Tenant + Personal Microsoft accounts” under Supported account types."
)


class MicrosoftError(Exception):
    """Safe to show to a user or an agent without identity provider details."""


@dataclass(frozen=True)
class Account:
    id: str  # Local connection ID. Reconnecting invalidates old agent permissions.
    subject: str
    label: str
    client_id: str
    scopes: tuple[str, ...]
    expires: float
    access: str = field(repr=False)
    refresh: str = field(repr=False)


def current() -> Account | None:
    try:
        value = get_secret_store().read_private(ACCOUNT_KEY)
        if not value:
            return None
        data = json.loads(value)
        data["scopes"] = tuple(data["scopes"])
        return Account(**data)
    except (RuntimeError, TypeError, KeyError, ValueError):
        raise MicrosoftError(
            "Cannot read the Microsoft account. Check your system keyring."
        ) from None


def _save(account: Account | None) -> None:
    try:
        value = json.dumps(asdict(account)) if account else None
        get_secret_store().write_private(ACCOUNT_KEY, value)
    except RuntimeError:
        raise MicrosoftError(
            "Unlock your system keyring to update the Microsoft account."
        ) from None


def disconnect() -> None:
    _save(None)


def require(account_id: str, scopes: tuple[str, ...] = ()) -> Account:
    account = current()
    if not account or account.id != account_id:
        raise MicrosoftError("Connect Microsoft in Settings → Integrations → Accounts.")
    if not set(scopes).issubset(account.scopes):
        raise MicrosoftError("Update Microsoft access in Settings → Integrations → Accounts.")
    return account


async def _response_data(response: httpx.Response) -> dict:
    raw = bytearray()
    async for chunk in response.aiter_bytes():
        if len(raw) + len(chunk) > 1_000_000:
            raise MicrosoftError("Microsoft returned too much data. Narrow the request.")
        raw.extend(chunk)
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError
    return result


async def _request(
    url: str,
    *,
    method: str,
    form: dict | None = None,
    token: str = "",
    params: dict | None = None,
    body: dict | None = None,
) -> dict:
    # Neither OAuth nor Graph credentials may follow redirects. Never pass raw
    # server errors, authentication codes or query strings to the model.
    headers = {}
    if token:
        headers = {
            "Authorization": f"Bearer {token}",
            "Prefer": 'outlook.body-content-type="text"',
        }
    try:
        async with (
            httpx.AsyncClient(timeout=20, follow_redirects=False) as client,
            client.stream(
                method, url, headers=headers, params=params, data=form, json=body
            ) as response,
        ):
            if response.status_code == 429:
                raise MicrosoftError("Microsoft is rate limiting requests. Try again later.")
            if method == "GET" and response.status_code == 400:
                raise MicrosoftError("Microsoft Graph rejected the read request (HTTP 400).")
            if form is not None and response.status_code in (400, 401, 403):
                try:
                    error = await _response_data(response)
                except ValueError:
                    error = {}
                if error.get("error") in ("unauthorized_client", "invalid_client"):
                    raise MicrosoftError(_CLIENT_HELP)
                raise MicrosoftError(
                    "Microsoft denied sign-in. Check the desktop client ID, account type "
                    "and access policy, then reconnect."
                )
            if response.status_code in (401, 403):
                raise MicrosoftError(
                    "Microsoft denied access. Check permissions or contact your administrator."
                )
            if response.status_code == 404:
                raise MicrosoftError(
                    "The Microsoft item or service is unavailable for this account."
                )
            response.raise_for_status()
            if response.status_code in (202, 204):
                return {}
            return await _response_data(response)
    except (httpx.HTTPError, ValueError):
        if form is None and method != "GET":
            raise MicrosoftError(
                "Could not confirm the Microsoft action. Check before retrying."
            ) from None
        raise MicrosoftError(
            "Could not complete the Microsoft request. Check access and try again."
        ) from None


async def graph(
    token: str,
    path: str,
    *,
    params: dict | None = None,
    body: dict | None = None,
    method: str | None = None,
) -> dict:
    if method is None:
        method = "POST" if body is not None else "GET"
    return await _request(GRAPH + path, method=method, token=token, params=params, body=body)


async def _identity(token: str) -> tuple[str, str]:
    data = await graph(token, "", params={"$select": "id,mail,userPrincipalName,displayName"})
    subject = data.get("id")
    if not isinstance(subject, str) or not subject.strip():
        raise MicrosoftError("Microsoft did not return an account identity.")
    # Addresses and display names can change. Only the Graph user ID binds the grant.
    for key in ("mail", "userPrincipalName", "displayName"):
        label = data.get(key)
        if isinstance(label, str) and label.strip():
            return subject, label.strip()
    return subject, subject


def _scope(scopes: tuple[str, ...]) -> str:
    return " ".join(("offline_access", "User.Read", *scopes))


async def _exchange(
    client_id: str, scopes: tuple[str, ...], **grant: str
) -> tuple[str, str, float]:
    data = await _request(
        _AUTHORITY + "/token",
        method="POST",
        form={"client_id": client_id, "scope": _scope(scopes), **grant},
    )
    access = data.get("access_token")
    refresh = data.get("refresh_token") or grant.get("refresh_token")
    ttl = data.get("expires_in")
    if not isinstance(access, str) or not access or type(ttl) is not int or ttl <= 0:
        raise MicrosoftError("Incomplete Microsoft token. Reconnect your account.")
    if not isinstance(refresh, str) or not refresh:
        raise MicrosoftError("Sign in again and allow Microsoft to maintain access.")
    granted = {
        s.lower().removeprefix("https://graph.microsoft.com/")
        for s in str(data.get("scope", "")).split()
    }
    if not all(s.lower() in granted for s in ("User.Read", *scopes)):
        raise MicrosoftError(
            "Some Microsoft permissions were declined. Select fewer services or retry."
        )
    return access, refresh, time.time() + ttl


async def connect(
    client_id: str, *, scopes: tuple[str, ...] = (), account_id: str = ""
) -> Account:
    try:
        client_id = str(UUID(client_id.strip()))
    except ValueError:
        raise MicrosoftError("Paste the Application (client) ID from Microsoft Entra.") from None
    before = require(account_id) if account_id else current()
    if before and (not account_id or client_id != before.client_id):
        raise MicrosoftError("Disconnect Microsoft before switching accounts or applications.")
    if before and set(scopes).issubset(before.scopes):
        # Disable local access immediately, even offline. Microsoft manages revocation.
        account = replace(before, scopes=scopes)
        _save(account)
        return account
    state = secrets.token_urlsafe(32)
    verifier, challenge = pkce_pair()
    callback = LocalOAuthCallbackServer(path="/", state=state)
    try:
        await callback.start()
        params = {
            "client_id": client_id,
            "redirect_uri": callback.localhost_uri,
            "response_type": "code",
            "response_mode": "query",
            "scope": _scope(scopes),
            "state": state,
            "prompt": "select_account",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if not webbrowser.open(f"{_AUTHORITY}/authorize?{urlencode(params)}"):
            raise MicrosoftError("Could not open the default browser.")
        answer = await callback.wait_for_callback()
        if answer.state != state or (
            answer.iss
            and not re.fullmatch(
                r"https://login\.microsoftonline\.com/(?:common|[a-fA-F0-9-]{36})/v2\.0",
                answer.iss,
            )
        ):
            raise MicrosoftError("Microsoft sign-in could not be verified.")
    except TimeoutError:
        raise MicrosoftError("Microsoft sign-in timed out.") from None
    except OAuthCallbackError as exc:
        if exc.code in ("unauthorized_client", "invalid_client"):
            raise MicrosoftError(_CLIENT_HELP) from None
        raise MicrosoftError("Microsoft sign-in was cancelled or denied.") from None
    except (OSError, RuntimeError, webbrowser.Error):
        raise MicrosoftError("Microsoft sign-in was cancelled or could not start.") from None
    finally:
        await callback.stop()
    access, refresh, expires = await _exchange(
        client_id,
        scopes,
        grant_type="authorization_code",
        code=answer.code,
        redirect_uri=callback.localhost_uri,
        code_verifier=verifier,
    )
    subject, label = await _identity(access)
    if before and before.subject != subject:
        raise MicrosoftError("Select the original Microsoft account or disconnect it first.")
    account = Account(
        account_id or secrets.token_hex(16),
        subject,
        label,
        client_id,
        scopes,
        expires,
        access,
        refresh,
    )
    async with _LOCK:
        existing = current()
        if (existing.id if existing else "") != account_id or (
            existing and before and existing.scopes != before.scopes
        ):
            raise MicrosoftError("The Microsoft account changed. Try again.")
        _save(account)
    return account


async def access_token(account_id: str, scopes: tuple[str, ...] = ()) -> str:
    async with _LOCK:
        account = require(account_id, scopes)
        if account.expires > time.time() + 90:
            return account.access
        access, refresh, expires = await _exchange(
            account.client_id,
            account.scopes,
            grant_type="refresh_token",
            refresh_token=account.refresh,
        )
        subject, label = await _identity(access)
        if subject != account.subject or require(account_id, scopes) != account:
            raise MicrosoftError("The Microsoft account changed. Reconnect and try again.")
        _save(replace(account, label=label, access=access, refresh=refresh, expires=expires))
        return access


async def verify(account_id: str) -> str:
    subject, label = await _identity(await access_token(account_id))
    if subject != require(account_id).subject:
        raise MicrosoftError("The Microsoft account changed. Reconnect and try again.")
    return label
