"""MCP discovery with fake network responses and isolated settings."""

import hashlib
import io
import json
import sys
import zipfile
from threading import Event

import httpx
import pytest
from PySide6.QtCore import Qt

from roomkit_assistant import mcp_registry as registry
from roomkit_assistant.mcp_bundle import BundleError, bundle_dir
from roomkit_assistant.mcp_picks import PICKS
from roomkit_assistant.mcp_registry import Listing, RegistryClient, RegistryError, Source
from roomkit_assistant.widgets.settings.catalog_controls import CatalogRow
from roomkit_assistant.widgets.settings.mcp_page import _MCPPage

REMOTE = {"type": "streamable-http", "url": "https://example.org/mcp"}
RELEASE = "https://github.com/org/editor/releases/download/v1/editor.mcpb"


def row(name="org.example/editor", **fields):
    return {
        "server": {"name": name, "version": "1.0", **fields},
        "_meta": {
            "io.modelcontextprotocol.registry/official": {"status": "active", "isLatest": True}
        },
    }


def package(url=RELEASE, digest="1" * 64):
    return {
        "registryType": "mcpb",
        "transport": {"type": "stdio"},
        "identifier": url,
        "fileSha256": digest,
    }


def client_for(response):
    return RegistryClient(httpx.MockTransport(lambda _: response))


def archive(version="1.0"):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(
            "manifest.json",
            json.dumps(
                {
                    "manifest_version": "0.4",
                    "name": "Editor",
                    "version": version,
                    "author": {"name": "Example"},
                    "server": {"type": "node", "entry_point": "server.js"},
                }
            ),
        )
        archive.writestr("server.js", "throw Error('Never execute this during installation')")
    return stream.getvalue()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(registry, "public_http_url", lambda url: url)


def test_search_only_requests_latest_registry_page_and_filters_results(monkeypatch):
    calls = []

    def refuse_dns(url):
        raise AssertionError("Browsing must not contact publishers")

    monkeypatch.setattr(registry, "public_http_url", refuse_dns)
    old = row(remotes=[REMOTE])
    old["_meta"][registry._OFFICIAL]["isLatest"] = False
    inactive = row(remotes=[REMOTE])
    inactive["_meta"][registry._OFFICIAL]["status"] = "deprecated"
    other = "win32" if sys.platform != "win32" else "linux"
    packages = [
        package(digest="z" * 64),
        package("https://example.org/file.mcpb"),
        package(RELEASE.replace("editor.mcpb", f"editor.{other}.mcpb")),
        {"registryType": "npm", "identifier": "package"},
    ]

    def respond(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "servers": [
                    None,
                    {},
                    inactive,
                    old,
                    row(packages=packages),
                    row(title="Edi\u202etor", remotes=[REMOTE, REMOTE], packages=[package()]),
                ],
                "metadata": {"nextCursor": "opaque/+?="},
            },
        )

    result = RegistryClient(httpx.MockTransport(respond)).search(" editor ", "page 2/+?", Event())
    (request,) = calls
    assert str(request.url.copy_with(query=None)) == registry.REGISTRY
    assert dict(request.url.params) == {
        "search": "editor",
        "limit": "50",
        "version": "latest",
        "cursor": "page 2/+?",
    }
    assert "authorization" not in request.headers and "cookie" not in request.headers
    assert result.cursor == "opaque/+?=" and result.skipped == 5
    (entry,) = result.listings
    assert entry.title == "Editor"
    assert entry.sources == (
        Source("streamable_http", REMOTE["url"]),
        Source("stdio", RELEASE, "1" * 64),
    )


def test_only_complete_public_urls_and_no_header_values_are_imported():
    bad = [
        "http://example.org/mcp",
        "https://localhost/mcp",
        "https://127.1",
        "https://[::1]",
        "https://user:pass@example.org",
        "https://example.org/?token=abc",
        "https://{tenant}.example.org",
        "https://example.org/%7Btenant%7D",
        "https://office.local",
        "https://example.org:bad",
        "https://example.org\\@localhost",
        "https://example.org#secret",
    ]
    remotes = [dict(REMOTE, url=url) for url in bad]
    remotes.append(
        dict(
            REMOTE,
            type="sse",
            headers=[
                {"name": "Authorization", "value": "Bearer wrong"},
                {"name": "X-Org", "value": "do not use", "isRequired": True},
                {"name": "User\nAuthorization", "isRequired": True},
            ],
        )
    )
    client = client_for(httpx.Response(200, json={"servers": [row(remotes=remotes)]}))
    (listing,) = client.search("org", "", Event()).listings
    (source,) = listing.sources
    config = client.prepare(listing, source, Event())
    assert config["transport"] == "sse"
    assert config["headers"] == "X-Org:" and config["auth"] == "bearer"
    assert not config["enabled"] and not config["skills"] and not config["instructions"]
    assert listing.existing([config]) == 0
    assert listing.existing([{**config, "url": "https://another.example.org"}]) == -1


def test_public_dns_check_required_on_add(monkeypatch):
    monkeypatch.setattr(registry, "public_http_url", lambda _: None)
    with pytest.raises(RegistryError, match="public"):
        RegistryClient().prepare(PICKS[1], PICKS[1].sources[0], Event())


@pytest.mark.parametrize(
    "response, match",
    [
        (httpx.Response(503), "503"),
        (httpx.Response(200, content=b"bad data"), "Cannot read"),
        (httpx.Response(200, json={"servers": {}}), "Unexpected"),
        (httpx.Response(200, headers={"content-length": "10000000"}), "size limit"),
    ],
)
def test_registry_errors(response, match):
    with pytest.raises(RegistryError, match=match):
        client_for(response).search("demo", "", Event())


def test_download_must_match_expected_hash_before_parsing():
    source = Source("stdio", RELEASE, "1" * 64)
    client = client_for(httpx.Response(200, content=b"invalid file"))
    with pytest.raises(BundleError, match="SHA-256"):
        client.prepare(Listing("test/app", "App", "", "", (source,)), source, Event())


def test_download_rechecks_each_redirect_and_enforces_limit(monkeypatch):
    source = Source("stdio", RELEASE, "1" * 64)
    listing = Listing("test/app", "App", "", "", (source,))
    seen = []

    def redirect(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://untrusted.example.org/asset"})

    with pytest.raises(RegistryError, match="not allowed"):
        RegistryClient(httpx.MockTransport(redirect)).prepare(listing, source, Event())
    assert seen == ["github.com"]
    monkeypatch.setattr(registry, "MAX_ARCHIVE", 3)
    with pytest.raises(RegistryError, match="size limit"):
        client_for(httpx.Response(200, stream=httpx.ByteStream(b"1234"))).prepare(
            listing, source, Event()
        )


@pytest.fixture
def page(qtbot):
    page = _MCPPage({})
    qtbot.addWidget(page)
    page.show()
    page.views.bar.setCurrentIndex(1)
    return page


def visible_rows(discover):
    return [r for r in discover.browser.findChildren(CatalogRow) if r.isVisible()]


def test_typing_is_local_then_lookup_paginates_with_no_implicit_add(page, qtbot):
    discover = page.discover
    calls = []

    def respond(request):
        calls.append(dict(request.url.params))
        if len(calls) == 1:
            return httpx.Response(
                200, json={"servers": [row(remotes=[REMOTE])], "metadata": {"nextCursor": "next"}}
            )
        return httpx.Response(
            200,
            json={"servers": [row(remotes=[REMOTE]), row("org.example/tools", remotes=[REMOTE])]},
        )

    discover.client = RegistryClient(httpx.MockTransport(respond))
    assert len(visible_rows(discover)) == len(PICKS)
    discover.search.setText("réunion")
    qtbot.waitUntil(lambda: len(visible_rows(discover)) == 1)
    assert [r.title.text() for r in visible_rows(discover)] == ["Notion"]
    discover.search.setText("editor")
    assert not calls
    qtbot.keyClick(discover.search, Qt.Key_Return)
    qtbot.waitUntil(discover.more.isVisible)
    discover.more.click()
    qtbot.waitUntil(lambda: len(visible_rows(discover)) == 2)
    assert "cursor" not in calls[0] and calls[1]["cursor"] == "next"
    assert not discover.more.isVisible() and not page._servers
    discover.search.clear()
    qtbot.waitUntil(lambda: len(visible_rows(discover)) == len(PICKS))


@pytest.mark.parametrize(
    "query,auth", [("Notion", "oauth2"), ("GitHub", "bearer"), ("Météo simple", "none")]
)
def test_remote_review_add_and_manage_no_duplicate(page, qtbot, query, auth):
    discover = page.discover
    discover.search.setText(query)
    qtbot.waitUntil(lambda: len(visible_rows(discover)) == 1)
    (item,) = visible_rows(discover)
    item.manage.click()
    assert discover.details.isVisible() and not page._servers
    discover.confirm.click()
    qtbot.waitUntil(lambda: page._stack.currentIndex() == 1)
    (config,) = json.loads(page.get_servers_json())
    assert config["name"] == query and config["auth"] == auth
    assert not config["enabled"] and not config["skills"] and not config["instructions"]
    page.back_button.click()
    page.views.bar.setCurrentIndex(1)
    qtbot.waitUntil(lambda: len(visible_rows(discover)) == 1)
    (added,) = visible_rows(discover)
    assert added.manage.text() == "Manage"
    added.manage.click()
    assert page._editing_row == 0 and len(page._servers) == 1


def test_cancelling_an_add_discards_late_result(page, qtbot, monkeypatch):
    discover = page.discover
    started, release, done = Event(), Event(), Event()

    def delayed(listing, source, stop):
        started.set()
        release.wait(3)
        done.set()
        return {"name": "Should be ignored"}

    monkeypatch.setattr(discover.client, "prepare", delayed)
    discover._open(PICKS[1])
    discover.confirm.click()
    qtbot.waitUntil(started.is_set)
    pending = discover._pending
    page.views.bar.setCurrentIndex(0)
    release.set()
    qtbot.waitUntil(done.is_set)
    assert pending.is_set()
    discover._completed(pending, {"name": "Late"})
    assert not page._servers
    page.views.bar.setCurrentIndex(1)
    assert discover.browser.isVisible()


def test_registry_bundle_preview_cancel_install_and_conflict(page, qtbot, monkeypatch):
    monkeypatch.setattr("roomkit_assistant.mcp_bundle.shutil.which", lambda *a, **kw: "/bin/node")
    data = archive()
    digest = hashlib.sha256(data).hexdigest()

    def respond(request):
        if request.url.host == "registry.modelcontextprotocol.io":
            return httpx.Response(
                200, json={"servers": [row(remotes=[REMOTE], packages=[package(digest=digest)])]}
            )
        if request.url.host == "github.com":
            return httpx.Response(
                302,
                headers={
                    "Location": "https://release-assets.githubusercontent.com/editor.mcpb?sig=123"
                },
            )
        return httpx.Response(200, content=data)

    discover = page.discover
    discover.client = RegistryClient(httpx.MockTransport(respond))
    discover.search.setText("editor")
    discover.lookup.click()
    qtbot.waitUntil(lambda: len(visible_rows(discover)) == 1)
    preview = page.bundle_import
    for cancel in (True, False):
        qtbot.waitUntil(lambda: len(visible_rows(discover)) == 1)
        visible_rows(discover)[0].manage.click()
        assert discover.options.count() == 2
        discover.options.setCurrentIndex(1)
        assert discover.destination.toPlainText() == RELEASE
        discover.confirm.click()
        qtbot.waitUntil(lambda: preview.isVisible() and preview.install.isEnabled())
        assert page._stack.currentIndex() == 2 and "SHA-256 matched" in preview.summary.text()
        assert not page._servers
        if cancel:
            preview.back.click()
            assert discover.browser.isVisible() and not page._servers
    preview.install.click()
    qtbot.waitUntil(lambda: page._stack.currentIndex() == 1)
    (server,) = json.loads(page.get_servers_json())
    assert not server["enabled"] and server["bundle"]["source"] == "org.example/editor"
    assert server["bundle"]["sha256"] == digest
    assert (bundle_dir(server["id"]) / "server.js").exists()
    assert discover._results["org.example/editor"].existing([server]) == 0
    # A different download with the same manifest name cannot replace this installation.
    other = archive("2.0")
    page._review_download(registry.inspect_bytes(other), "someone/else")
    assert not preview.install.isEnabled() and "already installed" in preview.status.text()
    assert page._servers[0]["id"] == server["id"]
