"""Read the official MCP registry without contacting the listed servers.

Search, DNS checks and bounded downloads run on workers. No server commands,
credential values, logos or instructions are imported from registry metadata.
"""

from __future__ import annotations

import io
import json
import platform
import re
import sys
import time
import unicodedata
import uuid
from dataclasses import dataclass
from threading import Event
from typing import Any, TypeGuard
from urllib.parse import unquote, urljoin, urlsplit

import httpx

from roomkit_assistant.mcp_bundle_install import MAX_ARCHIVE, Preview, inspect_bytes
from roomkit_assistant.url_policy import is_local_or_private_host, public_http_url

REGISTRY = "https://registry.modelcontextprotocol.io/v0.1/servers"
_OFFICIAL = "io.modelcontextprotocol.registry/official"
_RELEASE_HOSTS = {"github.com", "gitlab.com"}
_DOWNLOAD_HOSTS = _RELEASE_HOSTS | {
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
    "github-releases.githubusercontent.com",
    "storage.googleapis.com",
    "projects.blender.org",
}
_MAX_PAGE = 4 * 1024 * 1024
_LIMIT = 50


class RegistryError(ValueError):
    """Safe to show to the user, without request headers or signed URLs."""


@dataclass(frozen=True)
class Source:
    transport: str
    url: str
    digest: str = ""
    headers: tuple[str, ...] = ()
    auth: str = "none"

    @property
    def local(self) -> bool:
        return self.transport == "stdio"

    @property
    def label(self) -> str:
        if self.local:
            return "Bundle · " + unquote(self.url.rsplit("/", 1)[-1])
        return ("HTTP · " if self.transport == "streamable_http" else "SSE · ") + self.url

    def matches(self, server: dict[str, Any]) -> bool:
        if self.local:
            bundle = server.get("bundle")
            return bool(
                self.digest and isinstance(bundle, dict) and bundle.get("sha256") == self.digest
            )
        return server.get("transport") == self.transport and server.get("url") == self.url


@dataclass(frozen=True)
class Listing:
    name: str
    title: str
    description: str
    version: str
    sources: tuple[Source, ...]
    example: str = ""
    keywords: str = ""

    def existing(self, servers: list[dict]) -> int:
        return next(
            (
                i
                for i, server in enumerate(servers)
                if any(source.matches(server) for source in self.sources)
            ),
            -1,
        )


@dataclass(frozen=True)
class Results:
    listings: tuple[Listing, ...]
    cursor: str = ""
    skipped: int = 0


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(
        "".join(c for c in value[:limit] if not unicodedata.category(c).startswith("C")).split()
    )


def _safe_url(value: object) -> TypeGuard[str]:
    if not isinstance(value, str) or not value.startswith("https://") or len(value) > 2048:
        return False
    if any(c in value for c in '\\{}#<>"') or any(
        c.isspace() or not c.isprintable() for c in value
    ):
        return False
    try:
        parts = urlsplit(value)
        return (
            parts.username is None
            and parts.port in (None, 443)
            and parts.netloc.isascii()
            and "%" not in parts.netloc
            and bool(parts.hostname and ("." in parts.hostname or ":" in parts.hostname))
            and not (parts.hostname or "").rstrip(".").endswith((".local", ".internal"))
            and not is_local_or_private_host(parts.hostname)
        )
    except (ValueError, UnicodeError):
        return False


def _objects(value: Any) -> list[dict]:
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def _remote(item: dict) -> Source | None:
    transport = item.get("type")
    url = item.get("url")
    if transport not in ("streamable-http", "sse") or not _safe_url(url):
        return None
    # No embedded credentials, signed queries or unresolved URL templates in Settings.
    if "=" in urlsplit(url).query or re.search(r"%7[bd]", url, re.I):
        return None
    headers = []
    auth = "none"
    for entry in _objects(item.get("headers")):
        name = entry.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", name):
            continue
        if name.lower() == "authorization":
            auth = "bearer"
        elif entry.get("isRequired") is True:
            headers.append(name)
    return Source(transport.replace("-", "_"), url, headers=tuple(headers[:12]), auth=auth)


def _compatible(filename: str) -> bool:
    """Skip explicit mismatches, e.g. the five other Azure release builds."""
    parts = re.split("[^a-z0-9]+", filename.lower().replace("x86_64", "x64"))
    systems = {
        "osx": "darwin",
        "macos": "darwin",
        "darwin": "darwin",
        "win": "win32",
        "windows": "win32",
        "win32": "win32",
        "linux": "linux",
    }
    platforms = {systems[k] for k in parts if k in systems}
    if platforms and sys.platform not in platforms:
        return False
    arches = {"amd64": "x64", "x64": "x64", "arm64": "arm64", "aarch64": "arm64"}
    targets = {arches[k] for k in parts if k in arches}
    machine = platform.machine().lower().replace("x86_64", "x64")
    return not targets or arches.get(machine) in targets


def _bundle(item: dict) -> Source | None:
    if item.get("registryType") != "mcpb":
        return None
    url, digest = item.get("identifier"), item.get("fileSha256")
    transport = item.get("transport", {})
    if not isinstance(transport, dict) or transport.get("type") != "stdio":
        return None
    if (
        not _safe_url(url)
        or not isinstance(digest, str)
        or not re.fullmatch("[a-fA-F0-9]{64}", digest)
    ):
        return None
    parts = urlsplit(url)
    if (
        parts.hostname not in _RELEASE_HOSTS
        or parts.query
        or "/releases/" not in parts.path
        or not parts.path.lower().endswith(".mcpb")
        or not _compatible(parts.path.rsplit("/", 1)[-1])
    ):
        return None
    return Source("stdio", url, digest.lower())


def _listing(entry: dict) -> Listing | None:
    server = entry.get("server")
    meta = entry.get("_meta")
    official = meta.get(_OFFICIAL) if isinstance(meta, dict) else None
    if not isinstance(server, dict) or not isinstance(official, dict):
        return None
    if official.get("status") != "active" or official.get("isLatest") is not True:
        return None
    name = server.get("name")
    if not isinstance(name, str) or not re.fullmatch(
        r"[\w.-]{1,180}/[\w.-]{1,120}", name, re.ASCII
    ):
        return None
    sources = [_remote(r) for r in _objects(server.get("remotes"))]
    sources.extend(_bundle(p) for p in _objects(server.get("packages")))
    supported = tuple(dict.fromkeys(s for s in sources if s))[:32]
    if not supported:
        return None
    return Listing(
        name,
        _text(server.get("title"), 96) or name.split("/", 1)[1],
        _text(server.get("description"), 420),
        _text(server.get("version"), 80),
        supported,
    )


def _read(response: httpx.Response, maximum: int, cancel: Event, deadline: float) -> bytes:
    if response.status_code != 200:
        raise RegistryError(f"Request failed (HTTP {response.status_code}). Try again later.")
    size = response.headers.get("Content-Length", "")
    if size.isdigit() and (len(size) > 12 or int(size) > maximum):
        raise RegistryError("This download exceeds the size limit.")
    buffer = io.BytesIO()
    for chunk in response.iter_bytes(chunk_size=65536):
        if cancel.is_set() or time.monotonic() > deadline:
            raise RegistryError("The request stopped. Try again.")
        if buffer.tell() + len(chunk) > maximum:
            raise RegistryError("This download exceeds the size limit.")
        buffer.write(chunk)
    return buffer.getvalue()


class RegistryClient:
    """A fresh, unauthenticated HTTP client for each lookup or download."""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.transport = transport

    def search(self, query: str, cursor: str, cancel: Event) -> Results:
        params = {"search": query.strip(), "limit": str(_LIMIT), "version": "latest"}
        if cursor:
            params["cursor"] = cursor
        try:
            with (
                httpx.Client(transport=self.transport, timeout=12) as client,
                client.stream(
                    "GET", REGISTRY, params=params, headers={"Accept": "application/json"}
                ) as response,
            ):
                raw = _read(response, _MAX_PAGE, cancel, time.monotonic() + 20)
        except httpx.HTTPError as exc:
            raise RegistryError(
                "Cannot reach the MCP Registry. Check your connection and retry."
            ) from exc
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise RegistryError("Cannot read the registry response.") from exc
        if not isinstance(data, dict) or not isinstance(data.get("servers"), list):
            raise RegistryError("Unexpected registry response. Try again later.")
        metadata = data.get("metadata")
        more = metadata.get("nextCursor") if isinstance(metadata, dict) else ""
        if not isinstance(more, str) or len(more) > 1024 or more == cursor:
            more = ""
        listings = tuple(
            item for row in _objects(data["servers"])[:_LIMIT] if (item := _listing(row))
        )
        return Results(listings, more, len(data["servers"]) - len(listings))

    def prepare(self, listing: Listing, source: Source, cancel: Event) -> Preview | dict[str, Any]:
        if source not in listing.sources or not _safe_url(source.url):
            raise RegistryError("Invalid registry source.")
        if source.local:
            return self._download(source, cancel)
        url = public_http_url(source.url)
        if not url or cancel.is_set():
            raise RegistryError("Cannot verify this public server address. Check your connection.")
        # Keep instructions and skills off, just like a local bundle. The user
        # chooses credentials in the existing editor and explicitly enables it.
        return {
            "id": uuid.uuid4().hex,
            "name": listing.title,
            "transport": source.transport,
            "enabled": False,
            "instructions": False,
            "skills": False,
            "url": url,
            "auth": source.auth,
            "headers": "\n".join(f"{h}:" for h in source.headers),
        }

    def _download(self, source: Source, cancel: Event) -> Preview:
        url = source.url
        deadline = time.monotonic() + 90
        try:
            with httpx.Client(
                transport=self.transport, timeout=18, follow_redirects=False
            ) as client:
                for _ in range(5):
                    if cancel.is_set() or time.monotonic() > deadline:
                        raise RegistryError("The request stopped. Try again.")
                    if not _safe_url(url) or urlsplit(url).hostname not in _DOWNLOAD_HOSTS:
                        raise RegistryError("The download destination is not allowed.")
                    checked = public_http_url(url)
                    if not checked:
                        raise RegistryError("The download destination is not allowed.")
                    with client.stream(
                        "GET", checked, headers={"Accept-Encoding": "identity"}
                    ) as response:
                        if response.has_redirect_location:
                            url = urljoin(checked, response.headers["location"])
                            continue
                        data = _read(response, MAX_ARCHIVE, cancel, deadline)
                        return inspect_bytes(data, expected_digest=source.digest)
        except httpx.HTTPError as exc:
            raise RegistryError(
                "Cannot download this bundle. Check your connection and retry."
            ) from exc
        raise RegistryError("Too many bundle download redirects.")
