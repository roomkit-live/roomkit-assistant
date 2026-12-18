"""Loopback redirect receiver shared by desktop sign-in and MCP OAuth."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import logging
import secrets
from typing import NamedTuple
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)

_CALLBACK_PATH = "/callback"


def pkce_pair() -> tuple[str, str]:
    """Create a fresh verifier and its S256 challenge for a desktop sign-in."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


class OAuthCallbackError(RuntimeError):
    """Keep the OAuth error code separate from the provider's free-form text."""

    def __init__(self, code: str, description: str) -> None:
        super().__init__(f"OAuth error: {description}")
        self.code = code


class OAuthCallback(NamedTuple):
    """What the authorization server put in its redirect."""

    code: str
    state: str | None
    iss: str | None  # RFC 9207: who answered, checked by the SDK


class LocalOAuthCallbackServer:
    """Tiny HTTP server on ``127.0.0.1`` that receives the OAuth redirect.

    Parses ``?code=...&state=...`` (or ``?error=...``) from the browser
    redirect, sends back a friendly HTML page, and resolves a future.
    """

    def __init__(self, *, path: str = _CALLBACK_PATH, state: str | None = None) -> None:
        self._path = path
        self._state = state
        self._port: int = 0
        self._server: asyncio.Server | None = None
        self._future: asyncio.Future[OAuthCallback] | None = None

    async def start(self, port: int = 0) -> None:
        """Listen on *port* when it is free, else on any."""
        self._future = asyncio.get_running_loop().create_future()
        try:
            self._server = await asyncio.start_server(self._handle_connection, "127.0.0.1", port)
        except OSError:
            if not port:
                raise
            self._server = await asyncio.start_server(self._handle_connection, "127.0.0.1", 0)
        self._port = self._server.sockets[0].getsockname()[1]
        logger.info("OAuth callback server listening on port %d", self._port)

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self._port}{self._path}"

    @property
    def localhost_uri(self) -> str:
        """Microsoft registers the localhost hostname with a variable port."""
        return f"http://localhost:{self._port}{self._path}"

    async def wait_for_callback(self, timeout: float = 300) -> OAuthCallback:
        """Wait for the browser redirect."""
        assert self._future is not None  # noqa: S101
        return await asyncio.wait_for(self._future, timeout=timeout)

    async def _handle_connection(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            data = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10)
            request_line = data.split(b"\r\n")[0].decode("utf-8", errors="replace")
            # e.g. "GET /callback?code=abc&state=xyz HTTP/1.1"
            parts = request_line.split(" ")
            path = parts[1] if len(parts) > 1 else ""
            parsed = urlparse(path)
            if parts[0] != "GET" or parsed.path != self._path:
                # A favicon, or a page trying ports: not the redirect.
                await self._send_response(writer, 404, "")
                return
            params = parse_qs(parsed.query)
            if self._state is not None and params.get("state") != [self._state]:
                await self._send_response(writer, 400, "This sign-in request is not active.")
                return

            error = params.get("error", [None])[0]
            if error:
                desc = params.get("error_description", [error])[0]
                safe_desc = html.escape(desc, quote=True)
                body = (
                    "<html><body style='font-family:sans-serif;text-align:center;"
                    "padding:60px'>"
                    f"<h2>Authorization Failed</h2><p>{safe_desc}</p>"
                    "<p>You can close this tab.</p></body></html>"
                )
                await self._send_response(writer, 200, body)
                if self._future and not self._future.done():
                    self._future.set_exception(OAuthCallbackError(error, desc))
                return

            code = params.get("code", [None])[0]
            state = params.get("state", [None])[0]
            iss = params.get("iss", [None])[0]

            if code:
                body = (
                    "<html><body style='font-family:sans-serif;text-align:center;"
                    "padding:60px'>"
                    "<h2>Authorization Complete</h2>"
                    "<p>You can close this tab and return to roomkit assistant.</p>"
                    "</body></html>"
                )
                await self._send_response(writer, 200, body)
                if self._future and not self._future.done():
                    self._future.set_result(OAuthCallback(code, state, iss))
            else:
                body = (
                    "<html><body style='font-family:sans-serif;text-align:center;"
                    "padding:60px'>"
                    "<h2>Missing authorization code</h2>"
                    "<p>You can close this tab.</p></body></html>"
                )
                await self._send_response(writer, 400, body)
        except Exception:
            logger.debug("OAuth callback handler error", exc_info=True)
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    @staticmethod
    async def _send_response(writer: asyncio.StreamWriter, status: int, body: str) -> None:
        reason = {200: "OK", 404: "Not Found"}.get(status, "Bad Request")
        encoded = body.encode("utf-8")
        header = (
            f"HTTP/1.1 {status} {reason}\r\n"
            f"Content-Type: text/html; charset=utf-8\r\n"
            f"Content-Length: {len(encoded)}\r\n"
            f"Connection: close\r\n"
            f"\r\n"
        )
        writer.write(header.encode("utf-8") + encoded)
        await writer.drain()

    async def stop(self) -> None:
        # Cancel pending future to prevent leaks if browser never redirected
        if self._future is not None and not self._future.done():
            self._future.cancel()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
            logger.info("OAuth callback server stopped")
