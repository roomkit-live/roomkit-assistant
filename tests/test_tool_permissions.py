"""Desktop tool permissions from the draft through discovery and dispatch."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from mcp.types import Tool, ToolAnnotations
from PySide6.QtCore import QSettings
from roomkit.tools.context import tool_turn_context

from roomkit_assistant import desktop_profiles, operation_catalog
from roomkit_assistant.agent_profiles import (
    DEFAULT_RULE,
    DENIED,
    AgentLibrary,
    AgentProfile,
    ToolPermissions,
    ToolRule,
)
from roomkit_assistant.engine import Engine
from roomkit_assistant.mcp_manager import MCPManager
from roomkit_assistant.settings import load_setting, load_settings, save_settings
from roomkit_assistant.tool_access import ToolAccess
from roomkit_assistant.widgets.main_window import MainWindow
from roomkit_assistant.widgets.settings.agent_tools import AgentTools
from roomkit_assistant.widgets.settings.panel import SettingsPanel
from roomkit_assistant.widgets.settings.tools_page import ToolsPage

SERVER = {"id": "notes", "name": "Notes", "url": "https://example.org"}
GRANT = "mcp:notes"
ASK = ToolRule(conversation="ask", autonomous="ask")
AUTO = ToolRule(autonomous="allow")
JACK = AgentProfile(
    id="1" * 32,
    name="Jack",
    tools=(GRANT, "get_current_date", "get_current_time"),
    permissions=ToolPermissions(
        rules={"get_current_date": ASK},
        operations={GRANT: {"write_note": ASK, "read_note": AUTO, "delete_note": DENIED}},
    ),
)


def save(profile):
    library = AgentLibrary(profiles=(*AgentLibrary().profiles, profile))
    save_settings(
        {"agent_profiles": library.model_dump_json(), "mcp_servers": json.dumps([SERVER])}
    )


def tool(name, read_only=None):
    return Tool(
        name=name,
        description="private instructions",
        annotations=ToolAnnotations(read_only_hint=read_only),
        input_schema={"type": "object"},
    )


def test_global_sections_and_profile_folds_are_presentation_only(qtbot):
    page = ToolsPage({})
    qtbot.addWidget(page)
    before = page.get_settings()
    assert not any(section.button.isChecked() for section in page.sections.values())
    page.reveal(page.add_folder)
    assert page.sections["Files"].button.isChecked()
    assert page.add_folder.isVisibleTo(page)
    assert not page.sections["Web"].button.isChecked()
    page.disclosure.click()
    assert not page.sections["Files"].button.isChecked()
    page.disclosure.click()
    assert all(section.button.isChecked() for section in page.sections.values())
    assert page.get_settings() == before
    page.toggles["web_fetch"].click()
    assert "1/2" in page.sections["Web"].button.text()

    picker = AgentTools({})
    qtbot.addWidget(picker)
    picker.select(("web_search",))
    assert not picker.toggles["web_search"].isVisibleTo(picker)
    picker._sections["Web"].button.click()
    assert picker.toggles["web_search"].isVisibleTo(picker)
    picker.search.setText("get_current_date")
    assert picker.toggles["get_current_date"].isVisibleTo(picker)
    picker.search.clear()
    assert picker.toggles["web_search"].isVisibleTo(picker)
    assert not picker.toggles["get_current_date"].isVisibleTo(picker)
    picker.disclosure.click()
    assert not picker._sections["Web"].button.isChecked()
    picker.category_button.click()
    picker.categories.setCurrentItem(picker._items["Files"])
    assert picker.toggles["read"].isVisibleTo(picker)
    picker.category_button.click()
    assert not picker._group()
    assert picker.values() == ("web_search",)
    assert not picker.undo.isEnabled()


def test_editor_saves_individual_rules_and_undo_restores_them(qtbot):
    save(JACK)
    operation_catalog.save(GRANT, {"read_note": True, "write_note": False, "delete_note": False})
    panel = SettingsPanel()
    qtbot.addWidget(panel)
    panel._navigate("agent_profiles")
    page = panel.page("agent_profiles")
    page.catalog.rows[1].manage.click()
    page.editor.tabs.bar.setCurrentIndex(1)
    picker = page.editor.tools
    picker.search.setText("write_note")
    view = picker._operations[GRANT]
    assert view.isVisibleTo(picker)
    assert not view.fields["read_note"].isVisibleTo(view)
    assert not view.presets.isEnabled()
    assert not picker.remove.isEnabled()
    picker._rows[GRANT].expand.click()
    assert not view.isVisibleTo(picker)
    picker._rows[GRANT].expand.click()
    assert view.isVisibleTo(picker)
    view.fields["write_note"].conversation.setCurrentIndex(0)
    assert picker.permissions.rule(GRANT, "write_note") == DENIED
    picker.undo.click()
    assert picker.permissions == JACK.permissions
    picker.search.setText("Notes")
    picker._rows[GRANT].expand.click()
    view.presets.activated.emit(3)
    assert picker.permissions.rule(GRANT, "read_note") == DEFAULT_RULE
    assert picker.permissions.rule(GRANT, "write_note") == DENIED
    assert picker.permissions.rule(GRANT, "new_tool") == DENIED
    view.fields["read_note"].autonomous.setCurrentIndex(2)
    picker.toggles[GRANT].click()
    assert GRANT not in picker.permissions.operations
    picker.undo.click()
    assert picker.permissions.rule(GRANT, "read_note") == AUTO
    picker.search.setText("get_current_time")
    fields = picker._rows["get_current_time"].fields
    fields.autonomous.setCurrentIndex(2)
    fields.conversation.setCurrentIndex(1)
    assert picker.permissions.rule("get_current_time") == ASK
    assert AgentLibrary.read(load_setting("agent_profiles")).by_id()[JACK.id] == JACK
    panel.accept()
    saved = AgentLibrary.read(load_setting("agent_profiles")).by_id()[JACK.id]
    assert saved.permissions == picker.permissions
    assert saved.permissions.rule(GRANT, "write_note") == DENIED
    assert saved.revision == 2


async def test_refresh_caches_only_operation_names_and_hints(qtbot, monkeypatch):
    config = {**SERVER, "token": "private password"}
    picker = AgentTools({"mcp_servers": json.dumps([config])})
    qtbot.addWidget(picker)
    picker.select(JACK.tools, JACK.permissions)
    picker.search.setText("Notes")
    picker._rows[GRANT].expand.click()
    view = picker._operations[GRANT]
    assert view.catalog is None
    calls = []

    async def connect(manager):
        calls.append(manager._configs)
        manager._register_tools(object(), [tool("read_note", True), tool("read_guess")], "Notes")

    close = AsyncMock()
    monkeypatch.setattr(MCPManager, "connect_all", connect)
    monkeypatch.setattr(MCPManager, "close_all", close)
    view.refresh.click()
    await view._task
    assert len(calls) == 1 and len(calls[0]) == 1
    assert view.catalog == {"read_note": True, "read_guess": False}
    raw = QSettings().value(operation_catalog._key(GRANT))
    assert "private" not in raw and "example.org" not in raw
    assert picker.permissions == JACK.permissions
    monkeypatch.setattr(MCPManager, "connect_all", AsyncMock(side_effect=OSError()))
    view.refresh.click()
    await view._task
    assert "failed" in view.status.text()
    assert view.catalog == operation_catalog.read(GRANT)
    assert close.await_count == 2


def test_invalid_policies_and_unselected_grants_are_rejected():
    with pytest.raises(ValueError):
        ToolRule(conversation="ask", autonomous="allow")
    with pytest.raises(ValueError):
        ToolPermissions(rules={GRANT: AUTO})
    with pytest.raises(ValueError):
        AgentProfile(id=JACK.id, name="Test", permissions=JACK.permissions)
    with pytest.raises(ValueError):
        ToolPermissions(operations={GRANT: {"invalid operation": AUTO}})
    with pytest.raises(ValueError):
        ToolPermissions(rules={"read": {"conversation": "sometimes"}})


async def test_legacy_services_and_new_tools_are_denied_in_autonomy():
    old = AgentProfile(id=JACK.id, name="Old", tools=(GRANT, "cli:local", "account:mail"))
    origins = {
        "list_notes": (GRANT, "list_notes"),
        "shell": ("cli:local", ""),
        "list_mail": ("account:mail", "list_mail"),
    }
    access = ToolAccess(old, origins)
    for name in origins:
        assert access.offered(name, autonomous=False)
        assert not access.offered(name, autonomous=True)
    custom = old.model_copy(
        update={
            "permissions": ToolPermissions(
                rules={"cli:local": AUTO}, operations={"account:mail": {"list_mail": AUTO}}
            )
        }
    )
    access = ToolAccess(custom, origins)
    assert access.offered("list_mail", autonomous=True)
    assert access.offered("shell", autonomous=True)
    assert not access.offered("list_notes", autonomous=True)


async def test_profile_checks_chat_tasks_apps_aliases_and_revocation(qapp, monkeypatch):
    save(JACK)
    manager = MCPManager([SERVER])
    manager._register_tools(
        object(),
        [
            tool(n)
            for n in ("read_note", "write_note", "delete_note", "new_tool", "get_current_time")
        ],
        "Notes",
    )
    proxy = AsyncMock(return_value="allowed")
    monkeypatch.setattr(manager, "handle_app_tool_call", proxy)
    engine = Engine()
    engine._clients.mcp = manager
    engine._room_id = "chat"
    monkeypatch.setattr(engine, "_setup_mcp_tools", AsyncMock(return_value=manager.get_tools()))
    scoped = desktop_profiles.session_settings(load_settings(), JACK, typed=True)
    engine._session_settings = scoped
    tools = await engine._setup_tools(scoped)
    assert {t["name"] for t in tools.mcp} == {"read_note", "write_note", "new_tool"}
    assert {t["name"] for t in tools.builtin} == {"get_current_time", "get_date_info"}
    task = SimpleNamespace(room=SimpleNamespace(metadata={"task_id": "child"}))
    provider = tools.turn_config()
    assert {t.name for t in (await provider(None, task)).tools} == {
        "read_note",
        "write_note",
        "get_date_info",
    }
    requests = []

    def approve(request):
        requests.append(request)
        request.answer("ALLOW_ONCE")

    engine.workspace_approval_requested.connect(approve)
    assert "error" in await engine._dispatch_tool_call("delete_note", {})
    assert "error" in await engine.handle_app_tool_call("Wrong", "write_note", {})
    assert "error" in await engine.handle_app_tool_call("Notes", "delete_note", {})
    assert not requests
    assert "error" not in await engine._dispatch_tool_call("get_date_info", {})
    assert not requests[-1].background
    with tool_turn_context(room_id="task"):
        assert "error" in await engine._dispatch_tool_call("get_current_time", {})
        assert "error" in await engine.handle_app_tool_call("Notes", "new_tool", {})
        assert await engine.handle_app_tool_call("Notes", "write_note", {}) == "allowed"
        assert requests[-1].background
    assert len(requests) == 2
    save(AgentProfile(id=JACK.id, name="Jack"))
    assert "error" in await engine.handle_app_tool_call("Notes", "read_note", {})
    proxy.assert_awaited_once()


async def test_activity_approval_is_one_time_and_revocable(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    save(JACK)
    board = window._agent_activity
    access = ToolAccess(JACK, {"write_note": (GRANT, "write_note")})

    async def request():
        return await access.authorize(
            "write_note",
            {"value": "<b>literal</b>"},
            window._engine.workspace_approval_requested.emit,
            autonomous=True,
        )

    try:
        for action in ("allow", "deny", "revoke", "close"):
            save(JACK)
            pending = asyncio.create_task(request())
            await asyncio.sleep(0)
            assert not board.review_tool.isHidden()
            assert not pending.done()
            if action == "revoke":
                save(AgentProfile(id=JACK.id, name="Jack"))
            if action == "close":
                access.close()
            else:
                board._waiting[0].answer("DENY_ONCE" if action == "deny" else "ALLOW_ONCE")
            assert await pending is (action == "allow")
            assert board.review_tool.isHidden()
    finally:
        await window.shutdown()


def test_connected_account_commands_available_before_using_account(qtbot):
    from roomkit_assistant.account_config import microsoft_services

    cfg = microsoft_services("connected", {"mail": True})[0]
    key = "account:" + cfg["id"]
    picker = AgentTools({"account_tools": json.dumps([cfg])})
    qtbot.addWidget(picker)
    picker.select((key,))
    picker.reveal(key)
    assert cfg["id"] not in picker.search.text()
    operations = picker._operations[key]
    assert operations.isVisibleTo(picker)
    assert operations.catalog is not None, "Microsoft Mail operations unavailable in roomkit-tools"
    assert operations.catalog["microsoft_mail_list_messages"]
    assert not operations.catalog["microsoft_mail_send_mail"]
    operations.presets.activated.emit(3)
    assert picker.permissions.rule(key, "microsoft_mail_list_messages") == DEFAULT_RULE
    assert picker.permissions.rule(key, "microsoft_mail_send_mail") == DENIED


async def test_removal_of_server_during_review_rejects_call():
    save(JACK)
    access = ToolAccess(JACK, {"write_note": (GRANT, "write_note")})

    def remove(request):
        save_settings({"mcp_servers": "[]"})
        request.answer("ALLOW_ONCE")

    assert not await access.authorize("write_note", {}, remove, autonomous=False)


def test_denied_cli_is_not_probed_and_session_only_tools_cannot_be_granted(qtbot):
    settings = {"cli_tools": '[{"id":"local","name":"Local","command":"local"}]'}
    denied = AgentProfile(
        id=JACK.id,
        name="Jack",
        tools=("cli:local",),
        permissions=ToolPermissions(rules={"cli:local": DENIED}),
    )
    disabled = desktop_profiles.session_settings(settings, denied, typed=True)
    assert json.loads(disabled["cli_tools"]) == []
    picker = AgentTools(settings)
    qtbot.addWidget(picker)
    picker.select(("start_conversation_task", "cli:local"))
    assert not picker._rows["start_conversation_task"].fields.autonomous.isEnabled()
    assert picker._rows["cli:local"].fields.autonomous.isEnabled()


def test_single_setting_rechecks_legacy_accounts_until_the_first_save():
    key = "apple-mail-" + "4" * 32
    server = {"auth": "apple", "transport": "apple_mail", "id": key, "enabled": True}
    QSettings().setValue("room/mcp_servers", json.dumps([server]))
    assert load_setting("account_tools") == load_settings()["account_tools"]
    assert json.loads(load_setting("account_tools"))[0]["id"] == key
    save_settings({"account_tools": "[]"})
    assert json.loads(load_setting("account_tools")) == []
