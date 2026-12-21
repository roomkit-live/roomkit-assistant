"""Upgrade generated connections, their exact grants and existing tool sets."""

import json

from PySide6.QtCore import QSettings

from roomkit_assistant import account_config as config
from roomkit_assistant.agent_presets import ToolSets
from roomkit_assistant.agent_profiles import AgentProfile
from roomkit_assistant.desktop_profiles import session_settings
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.widgets.settings.agent_tool_choices import options

ACCOUNT = "a" * 32
APPLE = {
    "id": "apple-mail-" + "b" * 32,
    "name": "Apple Mail",
    "auth": "apple",
    "transport": "apple_mail",
    "enabled": True,
}
TODO = {
    "id": f"microsoft-{ACCOUNT}-todo",
    "name": "Microsoft · Microsoft To Do",
    "auth": "microsoft",
    "transport": "microsoft_graph",
    "url": config.GRAPH,
    "microsoft_account": ACCOUNT,
    "microsoft_service": "todo",
    "microsoft_extended": True,
}


def test_settings_and_grants_upgrade_without_changing_the_account(qapp):
    remote = {"id": "external", "name": "External", "command": "external"}
    QSettings().setValue("room/mcp_servers", json.dumps([remote, APPLE, TODO]))
    settings = load_settings()
    assert json.loads(settings["mcp_servers"]) == [remote]
    accounts = json.loads(settings["account_tools"])
    assert [a["id"] for a in accounts] == [APPLE["id"], TODO["id"]]
    assert accounts[1]["write"] is True
    grants = ("mcp:" + TODO["id"], "mcp:external")
    profile = AgentProfile(id="c" * 32, name="Planner", tools=grants)
    assert profile.tools == ("account:" + TODO["id"], "mcp:external")
    assert ToolSets(sets={"Planning": grants}).sets["Planning"] == profile.tools
    assert options(settings)[profile.tools[0]].group == "Accounts"
    allowed = session_settings(settings, profile, typed=True)
    assert json.loads(allowed["account_tools"]) == [accounts[1]]
    assert json.loads(allowed["mcp_servers"]) == [remote]
    save_settings({key: settings[key] for key in ("account_tools", "mcp_servers")})
    assert json.loads(load_settings()["account_tools"]) == accounts
    assert json.loads(QSettings().value("room/mcp_servers")) == [remote]


def test_invalid_stale_or_ambiguous_connections_do_not_enable_access():
    for entries in (
        [APPLE, APPLE],
        [TODO, TODO],
        [{**APPLE, "enabled": False}],
        [{**TODO, "url": "https://other.example"}],
        [{**TODO, "microsoft_account": "different"}],
        [{**TODO, "transport": "stdio"}],
    ):
        assert not config.enabled(config.migrate({"mcp_servers": entries})["account_tools"])
    settings = config.migrate({"account_tools": "[]", "mcp_servers": [TODO, APPLE]})
    assert settings == {"mcp_servers": "[]", "account_tools": "[]"}


async def test_older_wheel_reports_missing_tools_without_opening_any_server(monkeypatch):
    import pytest
    import roomkit_tools

    from roomkit_assistant import microsoft_graph
    from roomkit_assistant.account_tools import AccountTools
    from roomkit_assistant.microsoft_account import MicrosoftError

    monkeypatch.delattr(roomkit_tools, "MicrosoftGraph", raising=False)
    monkeypatch.delattr(roomkit_tools, "MicrosoftGraphTool", raising=False)
    settings = config.migrate({"mcp_servers": [TODO]})
    notices = []
    assert not AccountTools(None).install(settings, notices.append)
    assert "roomkit-tools" in notices[0]
    assert json.loads(settings["mcp_servers"]) == []
    with pytest.raises(MicrosoftError, match="roomkit-tools"):
        await microsoft_graph.test_services(config.entries(settings["account_tools"]))
