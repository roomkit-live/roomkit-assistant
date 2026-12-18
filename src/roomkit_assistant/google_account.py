"""A Google desktop account. No service scopes are needed to sign in.

The keyring record belongs to a single Google subject. Consumers hold only
the opaque connection ID, so reconnecting a different person cannot silently
grant an existing agent access to their data.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import time
import webbrowser
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from urllib.parse import urlencode

import httpx

from roomkit_assistant.oauth_callback import LocalOAuthCallbackServer
from roomkit_assistant.secret_store import get_secret_store

ACCOUNT_KEY = "google:account"
_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
_EXCHANGE_URL = "https://oauth2.googleapis.com/token"
_USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
_EMAIL = "https://www.googleapis.com/auth/userinfo.email"
_LOCK = asyncio.Lock()


class GoogleError(Exception):
    """An error safe to display or give to the agent."""


@dataclass(frozen=True)
class DesktopClient:
    client_id: str
    secret: str = field(repr=False)

    @classmethod
    def load(cls, path: Path) -> DesktopClient:
        """Only credentials come from the download. Never take an endpoint from it."""
        try:
            if path.stat().st_size > 65536:
                raise ValueError
            config = json.loads(path.read_text(encoding="utf-8"))["installed"]
            client_id, secret = config["client_id"], config["client_secret"]
            if not all(isinstance(s, str) and s.strip() for s in (client_id, secret)):
                raise ValueError
            return cls(client_id.strip(), secret.strip())
        except (KeyError, TypeError, ValueError, OSError):
            raise GoogleError("Choose the Google OAuth JSON for a Desktop app.") from None


@dataclass(frozen=True)
class Account:
    id: str
    subject: str
    email: str
    client: DesktopClient
    scopes: tuple[str, ...]
    expires: float
    access: str = field(repr=False)
    refresh: str = field(repr=False)
    resource: str = ""


def current(key: str = ACCOUNT_KEY) -> Account | None:
    try:
        data = get_secret_store().read_private(key)
        if not data:
            return None
        raw = json.loads(data)
        raw["client"] = DesktopClient(**raw["client"])
        raw["scopes"] = tuple(raw["scopes"])
        return Account(**raw)
    except (KeyError, RuntimeError, ValueError, TypeError):
        raise GoogleError("Cannot read the Google account. Check your system keyring.") from None


def _save(account: Account | None, key: str = ACCOUNT_KEY) -> None:
    try:
        data = json.dumps(asdict(account)) if account else None
        get_secret_store().write_private(key, data)
    except RuntimeError:
        raise GoogleError(
            "Cannot update the Google account. Unlock your system keyring."
        ) from None


def disconnect() -> None:
    """Forget the local account. Revocation at Google is a separate user decision."""
    _save(None)


def _require(account_id: str, key: str = ACCOUNT_KEY) -> Account:
    account = current(key)
    if account is None or account.id != account_id:
        raise GoogleError("Connect your Google account in Settings → Integrations → Accounts.")
    return account


async def _request(url: str, *, data: dict | None = None, bearer: str = "") -> dict:
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as http:
            if data is not None:
                response = await http.post(url, data=data)
            else:
                response = await http.get(url, headers={"Authorization": f"Bearer {bearer}"})
        if response.status_code in (400, 401, 403):
            raise GoogleError("Google denied access. Check your OAuth client and reconnect.")
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (httpx.HTTPError, ValueError):
        raise GoogleError("Could not reach Google or read its response. Try again.") from None


async def _identity(access: str) -> tuple[str, str]:
    info = await _request(_USERINFO, bearer=access)
    sub, email = info.get("sub"), info.get("email")
    if not isinstance(sub, str) or not sub or not isinstance(email, str) or not email:
        raise GoogleError("Google did not return an account identity.")
    if info.get("email_verified") is not True:
        raise GoogleError("Verify your email address with Google before connecting.")
    return sub, email


def _token(response: dict, scopes: tuple[str, ...], previous: str = "") -> tuple[str, str, float]:
    access = response.get("access_token")
    refresh = response.get("refresh_token") or previous
    ttl = response.get("expires_in")
    if not isinstance(access, str) or not access or not isinstance(ttl, int) or ttl <= 0:
        raise GoogleError("Incomplete Google token. Reconnect your account.")
    if not isinstance(refresh, str) or not refresh:
        raise GoogleError("Google did not grant offline access. Reconnect and allow access.")
    # Google may use the full userinfo URI for the email scope.
    if "scope" in response:
        granted = set(str(response["scope"]).split())
        if _EMAIL in granted:
            granted.add("email")
        if "profile" in granted:
            granted.add("https://www.googleapis.com/auth/userinfo.profile")
        if not {"openid", "email", *scopes} <= granted:
            raise GoogleError("Some permissions were declined. Select fewer services or retry.")
    return access, refresh, time.time() + ttl


async def _exchange(client: DesktopClient, **params: str) -> dict:
    return await _request(
        _EXCHANGE_URL,
        data={"client_id": client.client_id, "client_secret": client.secret, **params},
    )


async def connect(
    client: DesktopClient,
    *,
    scopes: tuple[str, ...] = (),
    account_id: str = "",
    key: str = ACCOUNT_KEY,
    resource: str = "",
) -> Account:
    """Ask explicitly for the complete desired grant. No incremental desktop OAuth."""
    before = _require(account_id, key) if account_id else current(key)
    if before and (not account_id or before.client != client or before.resource != resource):
        raise GoogleError("Disconnect the current account before switching Google clients.")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    callback = LocalOAuthCallbackServer(path="/", state=state)
    try:
        await callback.start()
        params = {
            "client_id": client.client_id,
            "redirect_uri": callback.redirect_uri,
            "response_type": "code",
            "scope": " ".join(("openid", "email", *scopes)),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if before:
            params["login_hint"] = before.subject
        if not webbrowser.open(f"{_AUTH}?{urlencode(params)}"):
            raise GoogleError("Could not open the default browser.")
        answer = await callback.wait_for_callback()
        if answer.state != state or answer.iss not in (None, "https://accounts.google.com"):
            raise GoogleError("Google sign-in could not be verified.")
    except TimeoutError:
        raise GoogleError("Google sign-in timed out.") from None
    except (OSError, RuntimeError, webbrowser.Error):
        raise GoogleError("Google sign-in was cancelled or could not start.") from None
    finally:
        await callback.stop()
    response = await _exchange(
        client,
        grant_type="authorization_code",
        code=answer.code,
        redirect_uri=callback.redirect_uri,
        code_verifier=verifier,
    )
    previous = before.refresh if before and before.scopes == scopes else ""
    access, refresh, expires = _token(response, scopes, previous)
    subject, email = await _identity(access)
    if before and subject != before.subject:
        raise GoogleError("Choose the original Google account or disconnect it first.")
    account = Account(
        account_id or secrets.token_hex(16),
        subject,
        email,
        client,
        scopes,
        expires,
        access,
        refresh,
        resource,
    )
    # A disconnect or another consent during the browser round trip takes precedence.
    async with _LOCK:
        existing = current(key)
        if (existing.id if existing else "") != account_id or (
            existing and before and existing.scopes != before.scopes
        ):
            raise GoogleError("The connected account changed. Try again.")
        _save(account, key)
    return account


async def access_token(
    account_id: str, scopes: tuple[str, ...] = (), *, key: str = ACCOUNT_KEY
) -> str:
    """Refresh once across concurrent clients, including after restarting the app."""
    async with _LOCK:
        account = _require(account_id, key)
        if not set(scopes).issubset(account.scopes):
            raise GoogleError("Update access in Settings → Integrations → Accounts.")
        if account.expires > time.time() + 90:
            return account.access
        response = await _exchange(
            account.client, grant_type="refresh_token", refresh_token=account.refresh
        )
        access, refresh, expires = _token(response, account.scopes, account.refresh)
        if _require(account_id, key) != account:
            raise GoogleError("The connected account changed. Try again.")
        _save(replace(account, access=access, refresh=refresh, expires=expires), key)
        return access


async def verify(account_id: str) -> str:
    """Check the identity directly with Google, independently of any service."""
    subject, email = await _identity(await access_token(account_id))
    if subject != _require(account_id).subject:
        raise GoogleError("Google account identity changed. Disconnect and sign in again.")
    return email
