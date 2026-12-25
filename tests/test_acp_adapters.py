"""Installing an agent from the project dialog and using it in project sessions."""

import json
import sys
from dataclasses import asdict
from unittest.mock import AsyncMock, Mock

import pytest

from roomkit_assistant import acp_adapters, component_installer
from roomkit_assistant.acp_model import AgentModel, SessionSettings
from roomkit_assistant.acp_projects import ACPProject
from roomkit_assistant.components import Installer, InstallPlan
from roomkit_assistant.widgets.settings import acp_page


def _npm_adapter(prefix, version):
    windows = sys.platform == "win32"
    name = "@agentclientprotocol/codex-acp"
    root = (prefix if windows else prefix / "lib") / "node_modules" / name
    root.mkdir(parents=True, exist_ok=True)
    (root / "package.json").write_text(json.dumps({"name": name, "version": version}))
    if windows:
        binary = prefix / "codex-acp.cmd"
        binary.touch()
    else:
        entry = root / "dist/index.js"
        entry.parent.mkdir(exist_ok=True)
        entry.touch(mode=0o755)
        binary = prefix / "bin/codex-acp"
        binary.parent.mkdir(exist_ok=True)
        if not binary.exists():
            binary.symlink_to("../lib/node_modules/@agentclientprotocol/codex-acp/dist/index.js")
    return binary


def test_keep_newer_external_adapters_and_custom_launchers(monkeypatch, tmp_path):
    monkeypatch.setattr(acp_adapters, "data_dir", lambda: tmp_path)
    _npm_adapter(tmp_path / "acp-adapters", "2.14.1")
    external = _npm_adapter(tmp_path / "external", "2.15.0")
    monkeypatch.setattr(acp_adapters, "resolve_command", lambda _: [str(external)])
    assert acp_adapters.agent_command("codex") == [str(external)]
    assert not acp_adapters.adapter_update("codex", "2.15.0")
    launcher = [str(tmp_path / "custom/bin/codex-acp")]
    monkeypatch.setattr(acp_adapters, "resolve_command", lambda _: launcher)
    assert acp_adapters.agent_command("codex") == launcher


def test_missing_node_offers_download_and_detects_an_external_install(
    qtbot, monkeypatch, tmp_path
):
    executables = {}
    monkeypatch.setattr(acp_adapters, "resolve_command", executables.get)
    monkeypatch.setattr(acp_adapters, "data_dir", lambda: tmp_path)
    opened = Mock(return_value=True)
    monkeypatch.setattr(acp_page.QDesktopServices, "openUrl", opened)
    page = acp_page.ACPPage({})
    qtbot.addWidget(page)
    editor = acp_page._ProjectDialog(None, page)
    qtbot.addWidget(editor)
    editor.agent.setCurrentIndex(editor.agent.findData("codex"))
    assert editor.adapter_action.text() == "Get Node.js…"
    assert not editor.test.isEnabled()
    editor.adapter_action.click()
    assert opened.call_args.args[0].host() == "nodejs.org"
    editor.agent.setCurrentIndex(editor.agent.findData("roomkit-code"))
    assert editor.adapter_action.isHidden()
    executables["codex-acp"] = ["/somewhere/codex-acp"]
    editor.agent.setCurrentIndex(editor.agent.findData("codex"))
    assert editor.adapter_action.isHidden()
    assert editor.adapter_status.text() == "Codex adapter installed."
    assert not editor.test.isEnabled()
    editor.folder.setText(str(tmp_path))
    assert editor.test.isEnabled()


@pytest.mark.parametrize("upgrade", [False, True])
async def test_install_failure_retry_and_reopen_while_installing(
    qtbot, monkeypatch, tmp_path, upgrade
):
    discover = AsyncMock(
        return_value=SessionSettings(AgentModel("installed-model"), {}, agent_version="2.14.1")
    )
    monkeypatch.setattr(acp_page, "test_connection", discover)
    runner = component_installer.ComponentInstaller()
    monkeypatch.setattr(component_installer, "_installer", runner)
    monkeypatch.setattr(acp_adapters, "data_dir", lambda: tmp_path)
    external = _npm_adapter(tmp_path / "external", "2.13.0") if upgrade else None
    commands = {"codex-acp": [str(external)]} if external else {}
    monkeypatch.setattr(acp_adapters, "resolve_command", commands.get)
    project = ACPProject("codex", "dev", str(tmp_path))
    page = acp_page.ACPPage({"acp_projects": json.dumps([asdict(project)])})
    qtbot.addWidget(page)
    bin_dir = tmp_path / "acp-adapters"
    source = tmp_path / "new"
    binary = bin_dir / _npm_adapter(source, "2.14.1").relative_to(source)
    script = "import sys; print('Network unavailable'); sys.exit(1)"

    def plan(_agent):
        return InstallPlan(Installer.APP, argv=(sys.executable, "-c", script))

    monkeypatch.setattr(component_installer, "adapter_install_plan", plan)
    monkeypatch.setattr(acp_page, "adapter_install_plan", plan)
    editor = acp_page._ProjectDialog(project, page)
    editor.show()
    if upgrade:
        assert page.catalog.rows[0].status.text() == "Update available"
        assert "2.13.0 · External" in editor.adapter_status.text()
        assert editor.adapter_status.toolTip() == str(external)
        assert editor.adapter_action.text() == "Update adapter to 2.14.1"
        assert project.command() == [str(external)]
    else:
        assert editor.adapter_action.text() == "Install adapter"
    with qtbot.waitSignal(runner.finished) as failed:
        editor.adapter_action.click()
        assert "Installing" in editor.adapter_status.text()
        assert not component_installer.busy_reason()
    assert not failed.args[1]
    assert "Network unavailable" in editor.feedback.text()
    assert editor.adapter_action.isEnabled()
    if upgrade:
        assert not editor._load_timer.isActive()
        assert project.command() == [str(external)]
        # Even a successful exit must not mistake the old PATH binary for an update.
        script = "pass"
        with qtbot.waitSignal(runner.finished) as unchanged:
            editor.adapter_action.click()
        assert not unchanged.args[1]

    script = f"import shutil; shutil.copytree({str(source)!r}, {str(bin_dir)!r}, symlinks=True)"
    with qtbot.waitSignal(runner.finished) as finished:
        editor.adapter_action.click()
        editor.reject()
        page._edit(0)
    assert finished.args == ["codex", True, "Codex adapter installed."]
    replacement = next(d for d in page.findChildren(acp_page._ProjectDialog) if d.isVisible())
    assert replacement.adapter_action.isHidden()
    assert "2.14.1 · RoomKit" in replacement.adapter_status.text()
    assert replacement.test.isEnabled()
    assert page.catalog.rows[0].description.text() == str(tmp_path)
    assert page.catalog.rows[0].status.text() == "Configured"
    assert project.command() == [str(binary)]
    qtbot.waitUntil(lambda: replacement.task is not None)
    await replacement.task
    discover.assert_awaited_once_with(project, "")
    assert "installed-model" in replacement.feedback.text()
    assert "2.14.1" not in replacement.feedback.text()
    if external:
        assert acp_adapters.adapter_version("codex", str(external)) == "2.13.0"


def test_each_adapter_install_uses_the_roomkit_data_folder(monkeypatch, tmp_path):
    npm_dir = tmp_path / "npm"
    npm_entry = npm_dir / "node_modules/npm/bin/npm-cli.js"
    npm_entry.parent.mkdir(parents=True)
    npm_entry.touch()
    executables = {"npm": [str(npm_dir / "npm")], "node": [str(npm_dir / "node")]}
    monkeypatch.setattr(acp_adapters, "resolve_command", executables.get)
    monkeypatch.setattr(acp_adapters, "data_dir", lambda: tmp_path / "App Data")
    for agent, package in (
        ("codex", "@agentclientprotocol/codex-acp@2.14.1"),
        ("claude-code", "@agentclientprotocol/claude-agent-acp@0.117.0"),
    ):
        plan = acp_adapters.adapter_install_plan(agent)
        assert plan.how is Installer.APP
        assert plan.argv[-5:] == (
            "install",
            "--global",
            "--prefix",
            str(tmp_path / "App Data/acp-adapters"),
            package,
        )
