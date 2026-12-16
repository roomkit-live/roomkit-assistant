"""Bounded site selection and auditable search outcomes on fictional pages."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from scenarios.test_job_watch import PAGE, POSTING, REQUEST, URL

from roomkit_assistant.skill_tasks import web
from roomkit_assistant.skill_tasks.jobs import Criteria
from roomkit_assistant.skill_tasks.sources import Scan, targets


def results(*urls):
    return {"data": {"payload": {"kind": "results", "results": [{"url": url} for url in urls]}}}


def criteria(**changes):
    return Criteria.model_validate(REQUEST["criteria"] | changes)


@pytest.mark.parametrize(
    "site",
    [
        "example.org OR test.org",
        "localhost",
        "192.0.2.1",
        "company.example/path",
        "https://example.org",
        "example.org:8080",
        "site:example.org",
        "server.local",
    ],
)
def test_sites_must_be_bare_public_hostnames(site):
    with pytest.raises(ValueError):
        criteria(sites=[site])


async def test_targets_share_the_page_budget_and_reject_unrelated_domains():
    search = AsyncMock()
    rule = criteria(sites=["JOBS.EXAMPLE", "Second.example", "third.example"])
    first = [f"https://jobs.example/{index}" for index in range(4)]
    second = "https://careers.second.example/a"
    search.search.side_effect = [
        results(*first),
        results("https://notsecond.example/other", second, second + "?utm_source=dup"),
        OSError(),
    ]
    scan = Scan()
    found = await targets(search, rule, scan)
    assert [url for url, _ in found] == [first[0], second, *first[1:]]
    assert [call.args[0] for call in search.search.await_args_list] == [
        f"site:{site} {rule.query}" for site in rule.sites
    ]
    assert [(s.site, s.status) for s in scan.sources] == [("third.example", "search failed")]


async def test_record_failed_pages_and_never_send_external_redirects_to_model(monkeypatch):
    import roomkit_tools

    search, fetch, provider = AsyncMock(), AsyncMock(), AsyncMock()
    provider.name = "mock"
    search.search.return_value = results(URL, URL + "a", URL + "b")
    page = {"http_ok": True, "content": PAGE, "final_url": URL}
    fetch.fetch.side_effect = [
        {"data": page},
        OSError(),
        {"data": page | {"final_url": "https://other.example/redirect"}},
    ]
    provider.generate.return_value = SimpleNamespace(content=json.dumps(POSTING))
    monkeypatch.setattr(roomkit_tools, "WebSearchTool", lambda **kw: search)
    monkeypatch.setattr(roomkit_tools, "WebFetchTool", lambda: fetch)
    monkeypatch.setattr(web, "search_backend", lambda settings: object())
    monkeypatch.setattr(web, "create_ai_provider", lambda *a, **kw: provider)
    scan = await web.scan(criteria(), {"vc_llm_provider": "mock"})
    assert not scan.failed and len(scan.matches) == 1
    assert [(s.url, s.status) for s in scan.sources] == [
        (URL, "matched"),
        (URL + "a", "unavailable"),
        (URL + "b", "outside scope"),
    ]
    provider.generate.assert_awaited_once()
    assert "careers.example" not in provider.generate.await_args.args[0].messages[0].content


def test_review_separates_work_mode_and_keeps_location_in_the_query():
    draft = criteria(location="Canada (remote)", query="Python developer remote", requirements=[])
    review = draft.for_review()
    assert review.location == "Canada" and review.query == "Python developer remote Canada"
    assert review.for_review() == review
    assert draft.query == "Python developer remote"
    page = PAGE.replace("Portugal", "Canada")
    posting = POSTING | dict(location="Canada", mode_quote="Remote within Canada")
    assert review.read(json.dumps(posting), URL, page)
    assert not review.read(json.dumps(posting), URL, PAGE)


def test_legacy_french_conditions_use_english_evidence_without_relaxing_keywords():
    rule = criteria(
        role="Développeur Python",
        location="Canada",
        sites=[],
        requirements=["Télétravail intégral", "Candidatures acceptées depuis le Canada", "Python"],
    )
    page = "Python Developer at Clear Coast. Remote within Canada. Python required."
    record = POSTING | dict(
        title="Python Developer",
        location="Canada",
        mode_quote="Remote within Canada",
        requirement_quotes=["Remote within Canada", "Remote within Canada", "Python required"],
    )
    assert rule.read(json.dumps(record), URL, page)
    assert not rule.read(json.dumps(record), URL, page.replace("Canada", "Japan"))
    assert not rule.read(json.dumps(record), URL, page.replace("Python required", "Other skills"))
