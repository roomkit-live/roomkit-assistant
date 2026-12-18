"""OAuth2 authentication support for MCP HTTP servers.

Implements token storage (SecretStore-backed), a local callback server for the
Authorization Code + PKCE flow, and a factory that wires everything together
into an ``OAuthClientProvider`` that the MCP SDK transports accept directly.  It
is an ``httpx2.Auth``: an ``httpx`` client refuses it, so its requests go through
the SDK's own client (``create_mcp_http_client``).
"""

from __future__ import annotations

import logging
import webbrowser
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from PySide6.QtCore import QSettings

from roomkit_assistant.oauth_callback import LocalOAuthCallbackServer as LocalOAuthCallbackServer
from roomkit_assistant.oauth_callback import OAuthCallback as OAuthCallback
from roomkit_assistant.secret_store import SecretStore, get_secret_store

logger = logging.getLogger(__name__)

_SETTINGS_PREFIX = "room/mcp_oauth"


# ---------------------------------------------------------------------------
# Token storage (SecretStore-backed)
# ---------------------------------------------------------------------------


class SecretTokenStorage:
    """Implements ``mcp.client.auth.TokenStorage`` backed by SecretStore.

    Legacy QSettings entries under ``room/mcp_oauth/{name}/`` are migrated on
    first read.

    Given *server_url*, the tokens are bound to it: the SDK sends whatever it
    reads here as a bearer to the server URL (and a refresh token to the
    authorization server it discovers from there), and a server keeps its id
    when its URL is edited. Tokens stored for another URL are dropped instead
    of read, so they never reach the new host. Tokens saved before the
    binding existed are adopted by the URL that reads them first.
    """

    def __init__(
        self,
        server_name: str,
        store: SecretStore | None = None,
        server_url: str | None = None,
    ) -> None:
        self._name = server_name
        self._store = store or get_secret_store()
        self._qs = QSettings()
        self._url = server_url.strip() if server_url else None
        self._binding_checked = False

    def _check_url_binding(self) -> None:
        """Drop the stored tokens if they were issued for another URL."""
        if self._url is None or self._binding_checked:
            return
        self._binding_checked = True
        bound = self._store.get_secret(self._secret_name("url"), "")
        if bound == self._url:
            return
        if bound:
            logger.warning(
                "MCP server %r: OAuth tokens were issued for another URL; "
                "dropping them so they are not sent to the new one",
                self._name,
            )
            clear_oauth_tokens(self._name, store=self._store)
        elif self._get_json("tokens") or self._get_json("client_info"):
            self._store.set_secret(self._secret_name("url"), self._url)

    def _bind_url(self) -> None:
        if self._url is not None:
            self._store.set_secret(self._secret_name("url"), self._url)

    def _key(self, suffix: str) -> str:
        return f"{_SETTINGS_PREFIX}/{self._name}/{suffix}"

    def _secret_name(self, suffix: str) -> str:
        return f"mcp_oauth:{self._name}:{suffix}"

    def _get_json(self, suffix: str) -> str | None:
        raw = self._store.get_secret(self._secret_name(suffix), "")
        if raw:
            return raw

        legacy = self._qs.value(self._key(suffix), None)
        if legacy is None:
            return None
        legacy_text = str(legacy)
        if legacy_text:
            self._store.set_secret(self._secret_name(suffix), legacy_text)
        self._qs.remove(self._key(suffix))
        self._qs.sync()
        return legacy_text or None

    def _set_json(self, suffix: str, value: str) -> None:
        self._store.set_secret(self._secret_name(suffix), value)
        self._qs.remove(self._key(suffix))
        self._qs.sync()

    # -- TokenStorage protocol -----------------------------------------------

    async def get_tokens(self):  # noqa: ANN201
        from mcp.shared.auth import OAuthToken

        self._check_url_binding()
        raw = self._get_json("tokens")
        if raw is None:
            return None
        try:
            return OAuthToken.model_validate_json(raw)
        except Exception:
            logger.debug("Failed to deserialize stored tokens for %r", self._name)
            return None

    async def set_tokens(self, tokens) -> None:
        self._check_url_binding()
        self._set_json("tokens", tokens.model_dump_json())
        self._bind_url()

    async def get_client_info(self):  # noqa: ANN201
        from mcp.shared.auth import OAuthClientInformationFull

        self._check_url_binding()
        raw = self._get_json("client_info")
        if raw is None:
            return None
        try:
            return OAuthClientInformationFull.model_validate_json(raw)
        except Exception:
            logger.debug("Failed to deserialize stored client_info for %r", self._name)
            return None

    async def set_client_info(self, client_info) -> None:
        self._check_url_binding()
        self._set_json("client_info", client_info.model_dump_json())
        self._bind_url()


# Backward-compatible name for any tests or integrations importing it.
QSettingsTokenStorage = SecretTokenStorage


# ---------------------------------------------------------------------------
# Provider factory
# ---------------------------------------------------------------------------


def _registered_port(client_info: Any) -> int:
    """The callback port *client_info* was registered with, 0 for none.

    An authorization server may compare the redirect URI to the registered one
    to the letter: a new port each time would be refused once registered.
    """
    for uri in getattr(client_info, "redirect_uris", None) or []:
        parsed = urlparse(str(uri))
        if parsed.hostname == "127.0.0.1" and parsed.port:
            return parsed.port
    return 0


async def create_oauth_provider(
    server_url: str,
    server_name: str,
    client_id: str | None = None,
    client_secret: str | None = None,
    scopes: str | None = None,
    open_url: Callable[[str], Any] | None = None,
) -> tuple:
    """Create an ``OAuthClientProvider`` + callback server for *server_url*.

    Returns ``(provider, callback_server)`` — the caller must manage the
    callback server's lifecycle (call ``stop()`` when done).  *open_url* shows
    the user the consent page, in the browser by default; it may raise to
    refuse, and the request that needed a token then fails.
    """
    from typing import Literal

    from mcp.client.auth import OAuthClientProvider
    from mcp.shared.auth import (
        AuthorizationCodeResult,
        OAuthClientInformationFull,
        OAuthClientMetadata,
    )

    storage = SecretTokenStorage(server_name, server_url=server_url)
    callback_server = LocalOAuthCallbackServer()
    await callback_server.start(_registered_port(await storage.get_client_info()))

    redirect_uri = callback_server.redirect_uri
    auth_method: Literal["none", "client_secret_post"] = (
        "none" if not client_secret else "client_secret_post"
    )

    metadata = OAuthClientMetadata(
        redirect_uris=[redirect_uri],  # type: ignore[list-item]  # Pydantic coerces str→AnyUrl
        token_endpoint_auth_method=auth_method,
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        scope=scopes or None,
        client_name="roomkit assistant",
    )

    # Pre-populate client registration if client_id is provided
    if client_id:
        client_info = OAuthClientInformationFull(
            client_id=client_id,
            client_secret=client_secret or None,
            redirect_uris=[redirect_uri],  # type: ignore[list-item]
            token_endpoint_auth_method=auth_method,
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            scope=scopes or None,
            client_name="roomkit assistant",
        )
        await storage.set_client_info(client_info)

    async def redirect_handler(auth_url: str) -> None:
        parsed = urlparse(auth_url)
        logger.info(
            "Opening browser for OAuth: %s://%s%s",
            parsed.scheme,
            parsed.netloc,
            parsed.path,
        )
        logger.debug("OAuth authorization URL: %s", auth_url)
        (open_url or webbrowser.open)(auth_url)

    async def callback_handler() -> AuthorizationCodeResult:
        # mcp 2.0 takes a model here, not the (code, state) tuple of 1.x.
        answer = await callback_server.wait_for_callback()
        return AuthorizationCodeResult(code=answer.code, state=answer.state, iss=answer.iss)

    provider = OAuthClientProvider(
        server_url=server_url,
        client_metadata=metadata,
        storage=storage,
        redirect_handler=redirect_handler,
        callback_handler=callback_handler,
    )

    return provider, callback_server


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def clear_oauth_tokens(server_name: str, store: SecretStore | None = None) -> None:
    """Remove stored OAuth tokens for *server_name*."""
    store = store or get_secret_store()
    for suffix in ("tokens", "client_info", "url", "google"):
        store.delete_secret(f"mcp_oauth:{server_name}:{suffix}")
    qs = QSettings()
    qs.remove(f"{_SETTINGS_PREFIX}/{server_name}")
    qs.sync()


def has_oauth_tokens(server_name: str, server_url: str | None = None) -> bool:
    """Return ``True`` if tokens are stored for *server_name*.

    With *server_url*, tokens issued for another URL do not count: they will
    be dropped, not used, on the next connection.
    """
    store = get_secret_store()
    if server_url is not None:
        bound = store.get_secret(f"mcp_oauth:{server_name}:url", "")
        if bound and bound != server_url.strip():
            return False
    if store.get_secret(f"mcp_oauth:{server_name}:tokens", ""):
        return True
    qs = QSettings()
    return qs.value(f"{_SETTINGS_PREFIX}/{server_name}/tokens", None) is not None
