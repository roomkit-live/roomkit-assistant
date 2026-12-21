"""Test the exact Microsoft mutations and approval boundaries with a local Graph stub."""

import asyncio
import json
import time
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from roomkit import ToolFailedError

from roomkit_assistant import microsoft_account as ms
from roomkit_assistant import microsoft_graph as graph
from roomkit_assistant.account_config import SERVICES, microsoft_services
from roomkit_assistant.account_tools import AccountTools

LIST = "/v1.0/me/todo/lists/L%3D"
TASK = LIST + "/tasks/T%2B"
ITEM = {"list_id": "L=", "task_id": "T+"}
TODO = "microsoft_todo_"


def tools(ask, write=True):
    client = AccountTools(ask)
    definitions = client.install(
        {"account_tools": microsoft_services("local", {"todo": write})}, pytest.fail
    )
    return client, {d["name"] for d in definitions}


@pytest.fixture
def graph_api(monkeypatch):
    pytest.importorskip("roomkit_tools.accounts", exc_type=ModuleNotFoundError)
    account = ms.Account(
        "local",
        "user",
        "user@example.com",
        "client",
        graph.requested_scopes(dict.fromkeys(SERVICES, True)),
        time.time() + 900,
        "token",
        "refresh",
    )
    api = SimpleNamespace(account=account, requests=[], reviews=[], status=None, target=None)
    client = httpx.AsyncClient

    def respond(request):
        assert request.url.host == "graph.microsoft.com"
        assert request.headers["Authorization"] == "Bearer token"
        path = request.url.raw_path.decode().split("?")[0]
        api.requests.append(
            (request.method, path, json.loads(request.content) if request.content else None)
        )
        if request.method == "GET":
            assert "$select" not in request.url.params
            target = (
                api.target
                or {
                    LIST: {"id": "L=", "displayName": "Production"},
                    TASK: {"id": "T+", "title": "Préparer le plan", "body": "private"},
                }[path]
            )
            return httpx.Response(200, json=target)
        if api.status is not None:
            return httpx.Response(api.status, json={"error": {"message": "private"}})
        if request.method == "DELETE":
            assert request.content == b""
            return httpx.Response(204)
        return httpx.Response(200, json={"id": "saved", "private": "ignored"})

    def allow(review):
        api.reviews.append(review)
        review.answer("ALLOW_ONCE")

    api.allow = allow
    monkeypatch.setattr(ms, "current", lambda: api.account)
    monkeypatch.setattr(
        ms.httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(respond), **kw)
    )
    return api


@pytest.mark.parametrize(
    ("tool", "args", "method", "path", "body", "target"),
    [
        (
            "create_task_list",
            {"display_name": "Essai"},
            "POST",
            "/v1.0/me/todo/lists",
            {"displayName": "Essai"},
            "",
        ),
        (
            "update_task_list",
            {"list_id": "L=", "display_name": "Show"},
            "PATCH",
            LIST,
            {"displayName": "Show"},
            "Production",
        ),
        ("delete_task_list", {"list_id": "L="}, "DELETE", LIST, None, "Production"),
        (
            "create_task",
            {"list_id": "L=", "title": "Plan"},
            "POST",
            LIST + "/tasks",
            {"title": "Plan"},
            "",
        ),
        (
            "update_task",
            {**ITEM, "status": "completed"},
            "PATCH",
            TASK,
            {"status": "completed"},
            "Préparer le plan",
        ),
        (
            "update_task",
            {**ITEM, "title": "Essai", "importance": "high", "due": "2026-12-20T12:00:00-05:00"},
            "PATCH",
            TASK,
            {
                "title": "Essai",
                "importance": "high",
                "dueDateTime": {"timeZone": "UTC", "dateTime": "2026-12-20T17:00:00"},
            },
            "Préparer le plan",
        ),
        ("delete_task", ITEM, "DELETE", TASK, None, "Préparer le plan"),
    ],
)
async def test_todo_mutation_is_approved_once(graph_api, tool, args, method, path, body, target):
    manager, _ = tools(graph_api.allow)
    try:
        result = await manager.call(TODO + tool, args)
    finally:
        manager.close()
    assert (
        json.loads(result)["result"]
        == {"POST": "Created", "PATCH": "Updated", "DELETE": "Deleted"}[method]
    )
    [review] = graph_api.reviews
    assert review.tool == tool and target in review.message
    assert "private" not in result + review.message
    if tool == "delete_task_list":
        assert "all of its tasks" in review.title
    before = [("GET", path, None)] if target else []
    assert graph_api.requests == [*before, (method, path, body)]


async def test_cannot_delete_without_consent_or_after_revocation(graph_api):
    with pytest.raises(ToolFailedError, match="require approval"):
        await tools(None)[0].call(TODO + "delete_task", ITEM)
    assert not graph_api.requests
    with pytest.raises(ToolFailedError, match="not approved"):
        await tools(lambda q: q.answer("DENY_ONCE"))[0].call(TODO + "delete_task", ITEM)

    def revoked(q):
        graph_api.account = None
        q.answer("ALLOW_ONCE")

    with pytest.raises(ToolFailedError, match="Connect Microsoft"):
        await tools(revoked)[0].call(TODO + "delete_task", ITEM)
    assert graph_api.requests == [("GET", TASK, None)] * 2


async def test_read_only_has_no_mutations_and_cannot_call_them(graph_api):
    _, all_names = tools(graph_api.allow)
    graph_api.account = replace(graph_api.account, scopes=("Tasks.Read",))
    client, names = tools(graph_api.allow, False)
    assert names == {
        TODO + "list_tasks",
        TODO + "list_task_lists",
    }
    for name in all_names - names:
        with pytest.raises(ToolFailedError, match="not enabled"):
            await client.call(name, ITEM)
    assert not graph_api.requests and not graph_api.reviews


async def test_bad_ids_unexpected_input_and_empty_changes_are_rejected(graph_api):
    client = tools(graph_api.allow)[0]
    for patch in (
        {},
        {"status": "other"},
        {"importance": "urgent"},
        {"due": "Monday"},
        {"task_id": "../bad", "title": "Bad"},
        {"title": "Bad", "method": "DELETE"},
    ):
        with pytest.raises(ToolFailedError):
            await client.call(TODO + "update_task", {**ITEM, **patch})
    assert not graph_api.requests and not graph_api.reviews
    graph_api.target = {"id": "other", "title": "Wrong"}
    with pytest.raises(ToolFailedError, match="verify"):
        await client.call(TODO + "delete_task", ITEM)
    assert graph_api.requests == [("GET", TASK, None)] and not graph_api.reviews


async def test_no_repeat_on_ambiguous_delete_and_no_action_after_close(graph_api):
    client = tools(graph_api.allow)[0]
    graph_api.status = 502
    with pytest.raises(ToolFailedError, match="Check before retrying") as error:
        await client.call(TODO + "delete_task", ITEM)
    assert "private" not in str(error.value)
    pending = asyncio.get_running_loop().create_future()
    client, _ = tools(pending.set_result)
    task = asyncio.create_task(client.call(TODO + "delete_task", ITEM))
    prompt = await asyncio.wait_for(pending, 3)
    client.close()
    prompt.answer("ALLOW_ONCE")
    with pytest.raises(ToolFailedError, match="not approved"):
        await task
    assert [m for m, _, _ in graph_api.requests] == ["GET", "DELETE", "GET"]
