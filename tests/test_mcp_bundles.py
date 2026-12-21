"""Local MCPB fixtures. Only the test's own stdio server is ever run."""

import json
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QFileDialog, QLineEdit, QMessageBox

from roomkit_assistant.mcp_bundle import BundleError, bundle_dir, installed_manifest
from roomkit_assistant.mcp_bundle_install import (
    inspect_bundle,
    stage_bundle,
    uninstall_bundle,
)
from roomkit_assistant.mcp_config import enabled_mcp_servers, mcp_server_problem
from roomkit_assistant.mcp_manager import MCPManager
from roomkit_assistant.secret_store import get_secret_store
from roomkit_assistant.settings import load_settings, save_settings
from roomkit_assistant.widgets.settings.mcp_page import _MCPPage


def manifest(kind="uv"):
    server = {"type": kind, "entry_point": "blmcp/__init__.py"}
    if kind == "uv":
        server["mcp_config"] = {"command": "uv", "args": ["run", "blender-mcp"]}
    return {
        "manifest_version": "0.4",
        "name": "Blender",
        "version": "1.0.3",
        "author": {"name": "Blender Lab"},
        "description": "Local test",
        "server": server,
        "compatibility": {"runtimes": {"python": ">= 3.10"}},
    }


def write_bundle(tmp_path, meta, extra=None, script="", project=True):
    path = tmp_path / "Sample file.mcpb"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps(meta))
        archive.writestr("blmcp/__init__.py", script)
        if project:
            archive.writestr("pyproject.toml", "")
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return path


def install(path):
    return stage_bundle(inspect_bundle(path)).publish()


def test_blender_uv_bundle_is_a_disabled_independent_copy(tmp_path, monkeypatch):
    monkeypatch.setattr("roomkit_assistant.mcp_bundle.shutil.which", lambda *a, **kw: "/bin/uv")
    path = write_bundle(tmp_path, manifest(), script="raise RuntimeError()")
    preview = inspect_bundle(path)
    path.write_bytes(b"download replaced")
    server = stage_bundle(preview).publish()
    assert not enabled_mcp_servers([server])
    assert not server["instructions"] and not server["skills"]
    server.pop("enabled")
    assert not enabled_mcp_servers([server])
    assert mcp_server_problem(server) is None
    command, args, env, root = installed_manifest(server).launch(server)
    assert command == "/bin/uv" and args == ["run", "blender-mcp"]
    assert set(env) == {"PATH"}
    assert root == bundle_dir(server["id"])
    assert (root / "pyproject.toml").is_file()
    assert (root / "blmcp/__init__.py").read_text() == "raise RuntimeError()"
    (root / "manifest.json").write_text("{}")
    assert "changed" in mcp_server_problem(server)
    uninstall_bundle(server)
    assert not root.exists() and path.read_bytes() == b"download replaced"
    assert "Reinstall" in mcp_server_problem(server)


@pytest.mark.parametrize(
    "name",
    [
        "../outside",
        "/abs",
        "C:/drive",
        "x\\outside",
        "manifest.JSON",
        "blmcp/../../bad",
        "folder/./name",
        ".venv/bin/python",
    ],
)
def test_bad_paths_and_preinstalled_uv_environment_are_rejected(tmp_path, name):
    path = write_bundle(tmp_path, manifest(), {name: "data"})
    with pytest.raises(BundleError):
        inspect_bundle(path)


def test_link_size_limits_and_invalid_zips(tmp_path, monkeypatch):
    symlink = zipfile.ZipInfo("out")
    symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
    path = write_bundle(tmp_path, manifest(), {symlink: "../elsewhere"})
    with pytest.raises(BundleError, match="links"):
        inspect_bundle(path)
    path.write_bytes(b"not a bundle")
    with pytest.raises(BundleError):
        inspect_bundle(path)
    with pytest.raises(BundleError, match="pyproject"):
        inspect_bundle(write_bundle(tmp_path, manifest(), project=False))
    monkeypatch.setattr("roomkit_assistant.mcp_bundle_install._MAX_CONTENTS", 32)
    with pytest.raises(BundleError, match="limit"):
        inspect_bundle(write_bundle(tmp_path, manifest()))


@pytest.mark.parametrize(
    "change",
    [
        {"manifest_version": "42.0"},
        {"compatibility": {"platforms": ["somewhere-else"]}},
        {"author": "a"},
        {"server": {"type": "node", "entry_point": "../server.js"}},
        {"server": {"type": "uv", "entry_point": "missing.py"}},
        {
            "server": {
                "type": "python",
                "entry_point": "blmcp/__init__.py",
                "mcp_config": {"command": "sh"},
            }
        },
        {
            "server": {
                "type": "binary",
                "entry_point": "blmcp/__init__.py",
                "mcp_config": {"command": "/bin/other"},
            }
        },
        {"user_config": {"d": {"type": "number", "min": 2, "max": 1}}},
    ],
)
def test_unsupported_bundles_are_refused_before_installation(tmp_path, change):
    with pytest.raises(BundleError):
        inspect_bundle(write_bundle(tmp_path, {**manifest(), **change}))


def test_binary_uses_the_installed_executable_and_platform_overrides(tmp_path):
    spec = manifest("binary")
    spec["server"].update(
        entry_point="bin/test",
        mcp_config={
            "command": "${__dirname}/bin/test",
            "env": {"COMMON": "yes"},
            "platform_overrides": {sys.platform: {"args": ["${HOME}"], "env": {"LOCAL": "yes"}}},
        },
    )
    executable = "bin/test.exe" if sys.platform == "win32" else "bin/test"
    server = install(write_bundle(tmp_path, spec, {executable: "test"}))
    command, args, env, cwd = installed_manifest(server).launch(server)
    assert command == str(cwd / executable)
    assert os.access(command, os.X_OK)
    assert args == [str(Path.home())] and env["LOCAL"] == env["COMMON"] == "yes"


@pytest.mark.skipif(os.name != "posix", reason="Unix executable permissions")
def test_binary_launcher_can_run_its_bundled_helper(tmp_path):
    spec = manifest("binary")
    spec["server"]["entry_point"] = "server/launch.sh"
    # Obsidian MCP 0.3.0 stores Unix permissions without file type bits.
    helper = zipfile.ZipInfo("server/obsidian-mcp-darwin-arm64")
    helper.create_system = 3
    helper.external_attr = 0o755 << 16
    files = {
        "server/launch.sh": '#!/bin/sh\nexec ./server/obsidian-mcp-darwin-arm64 "$@"\n',
        helper: "#!/bin/sh\necho ready\n",
        "server/data.json": "{}",
    }
    server = install(write_bundle(tmp_path, spec, files))
    command, args, env, cwd = installed_manifest(server).launch(server)
    assert stat.S_IMODE((cwd / helper.filename).stat().st_mode) == 0o700
    assert not os.access(cwd / "server/data.json", os.X_OK)
    result = subprocess.run(
        [command, *args], cwd=cwd, env=env, capture_output=True, check=True, timeout=5
    )
    assert result.stdout == b"ready\n"


@pytest.mark.skipif(os.name != "posix", reason="Unix executable permissions")
@pytest.mark.parametrize(
    ("kind", "system", "mode", "executable"),
    [
        ("binary", 3, 0o6777, True),  # Drop setuid, setgid and all group/other permissions.
        ("binary", 3, 0o655, False),  # No owner execute bit.
        ("binary", 0, 0o755, False),  # DOS attributes are not Unix permissions.
        ("node", 3, 0o755, False),
    ],
)
def test_bundle_helper_permissions(tmp_path, kind, system, mode, executable):
    helper = zipfile.ZipInfo("bin/helper")
    helper.create_system = system
    helper.external_attr = (stat.S_IFREG | mode) << 16
    server = install(write_bundle(tmp_path, manifest(kind), {helper: "data"}))
    installed = bundle_dir(server["id"]) / helper.filename
    if executable:
        assert stat.S_IMODE(installed.stat().st_mode) == 0o700
    else:
        assert not os.access(installed, os.X_OK)


def test_missing_runtime_and_uv_default_entry(tmp_path, monkeypatch):
    spec = manifest()
    del spec["server"]["mcp_config"]
    server = install(write_bundle(tmp_path, spec))
    monkeypatch.setattr("roomkit_assistant.mcp_bundle.shutil.which", lambda *a, **kw: None)
    assert "Install uv" in mcp_server_problem(server)
    monkeypatch.setattr("roomkit_assistant.mcp_bundle.shutil.which", lambda *a, **kw: "/bin/uv")
    _, args, _, cwd = installed_manifest(server).launch(server)
    assert args == ["run", str(cwd) + "/blmcp/__init__.py"]


def configurable():
    spec = manifest("node")
    spec["user_config"] = {
        "input": {"type": "string", "title": "Credential", "sensitive": True, "required": True},
        "limit": {"type": "number", "min": 0, "max": 9, "default": 2},
        "read_only": {"type": "boolean", "default": True},
        "targets": {"type": "directory", "multiple": True, "default": ["${HOME}/My Folder"]},
    }
    spec["server"]["mcp_config"] = {
        "command": "node",
        "args": [
            "${__dirname}/blmcp/__init__.py",
            "${user_config.targets}",
            "${user_config.limit}",
        ],
        "env": {"SESSION": "${user_config.input}", "SAFE": "${user_config.read_only}"},
    }
    return spec


def test_no_credentials_in_arguments(tmp_path):
    spec = configurable()
    spec["server"]["mcp_config"]["args"].append("--secret=${user_config.input}")
    with pytest.raises(BundleError, match="environment"):
        inspect_bundle(write_bundle(tmp_path, spec))


def test_review_cancel_install_edit_save_and_remove(qtbot, tmp_path, monkeypatch):
    path = write_bundle(tmp_path, configurable())
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(path), ""))
    monkeypatch.setattr("roomkit_assistant.mcp_bundle.shutil.which", lambda *a, **kw: "/bin/node")
    page = _MCPPage({})
    qtbot.addWidget(page)
    page.show()
    assert page.install_button.isVisible()
    page.install_button.click()
    preview = page.bundle_import
    qtbot.waitUntil(preview.install.isEnabled)
    assert "Blender Lab" in preview.summary.text()
    assert "unverified" in preview.warning.text()
    assert page.get_servers_json() == "[]"
    preview.cancelled.emit()
    assert page._stack.currentIndex() == 0 and page.get_servers_json() == "[]"
    page.install_button.click()
    qtbot.waitUntil(preview.install.isEnabled)
    preview.install.click()
    qtbot.waitUntil(lambda: page._stack.currentIndex() == 1)
    assert not page._enabled_check.isChecked()
    assert not page._enabled_check.isEnabled()
    assert not page.advanced.isVisible() and not page._connection_section.isVisible()
    inputs = page.bundle_settings.inputs
    assert inputs["input"].echoMode() == QLineEdit.Password
    inputs["input"].setText("private=value")
    inputs["limit"].setText("10")
    assert not page._enabled_check.isEnabled()
    inputs["limit"].setText("3")
    inputs["targets"].appendPlainText("/other path")
    assert page._enabled_check.isEnabled()
    page._enabled_check.click()
    save_settings(page.get_settings())
    assert "private=value" not in QSettings().value("room/mcp_servers")
    (server,) = enabled_mcp_servers(load_settings()["mcp_servers"])
    _, args, env, cwd = installed_manifest(server).launch(server)
    assert args == [
        str(cwd) + "/blmcp/__init__.py",
        str(Path.home()) + "/My Folder",
        "/other path",
        "3",
    ]
    assert env["SESSION"] == "private=value" and env["SAFE"] == "true"
    assert "private=value" not in repr(args)
    assert all(not k.startswith("MCPB_") for k in env)
    page._show_list()
    page._show_edit(0)
    assert not page._env_edit.toPlainText()
    page._show_list()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
    page._remove_server(0)
    assert cwd.exists()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    page._remove_server(0)
    save_settings(page.get_settings())
    assert not cwd.exists() and path.exists()
    assert not get_secret_store().get_secret(f"mcp_server:{server['id']}:env:MCPB_SECRET_input")
    page._add_server()
    assert page._connection_section.isVisible() and page.advanced.isVisible()


def test_replacing_a_bundle_does_not_inherit_enabled_state_or_config(qtbot, tmp_path, monkeypatch):
    original = install(write_bundle(tmp_path, manifest()))
    original.update(enabled=True, env="MCPB_SECRET_input=old")
    page = _MCPPage({"mcp_servers": json.dumps([original])})
    qtbot.addWidget(page)
    page.show()
    path = write_bundle(tmp_path, {**manifest(), "version": "2.0"})
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(path), ""))
    page.install_button.click()
    qtbot.waitUntil(page.bundle_import.install.isEnabled)
    assert page.bundle_import.install.text() == "Replace bundle"
    page.bundle_import.install.click()
    qtbot.waitUntil(lambda: page._stack.currentIndex() == 1)
    (updated,) = json.loads(page.get_servers_json())
    assert not updated["enabled"] and not updated["env"]
    assert updated["id"] != original["id"]
    assert not bundle_dir(original["id"]).exists()
    assert bundle_dir(updated["id"]).is_dir()


async def test_real_stdio_bundle_starts_only_when_enabled_in_its_own_directory(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "roomkit_assistant.mcp_bundle.shutil.which", lambda *a, **kw: sys.executable
    )
    script = """from pathlib import Path
from mcp.server.mcpserver import MCPServer
assert Path("manifest.json").is_file()
Path("started").write_text("yes")
app = MCPServer("test")
@app.tool()
def ping() -> str:
    return "pong"
app.run("stdio")
"""
    server = install(write_bundle(tmp_path, manifest("python"), script=script))
    root = bundle_dir(server["id"])
    disabled = MCPManager([server])
    await disabled.connect_all()
    assert not (root / "started").exists()
    server["enabled"] = True
    manager = MCPManager([server])
    try:
        await manager.connect_all()
        assert [t["name"] for t in manager.get_tools()] == ["ping"]
        assert (root / "started").read_text() == "yes"
    finally:
        await manager.close_all()


def test_corrupt_member_leaves_no_partial_installation(tmp_path):
    path = write_bundle(tmp_path, manifest(), script="unique-marker")
    path.write_bytes(path.read_bytes().replace(b"unique-marker", b"broken-marker"))
    preview = inspect_bundle(path)
    with pytest.raises(BundleError, match="unpack"):
        stage_bundle(preview)
    assert list(bundle_dir("0" * 32).parent.iterdir()) == []


def test_cancelling_before_publication_discards_the_staged_bundle(qtbot, tmp_path):
    page = _MCPPage({})
    qtbot.addWidget(page)
    page.show()
    pending = stage_bundle(inspect_bundle(write_bundle(tmp_path, manifest())))
    request_id = page.bundle_import._request
    page._show_list()
    page.bundle_import._completed(request_id, pending)
    assert not Path(pending.temporary.name).exists()
    assert not bundle_dir(pending.server["id"]).exists()
    assert page.get_servers_json() == "[]"


async def test_uv_launch_in_a_directory_with_spaces_uses_an_isolated_project(
    tmp_path, monkeypatch
):
    import shutil

    if not shutil.which("uv"):
        pytest.skip("uv is not installed")
    monkeypatch.setenv("HOME", str(tmp_path / "My Home"))
    spec = manifest()
    # Only our own test fixture, offline. Use the test interpreter's existing MCP SDK.
    spec["server"]["mcp_config"].update(
        args=["run", "--no-sync", sys.executable, "blmcp/__init__.py"],
        env={"UV_OFFLINE": "1", "UV_PYTHON_DOWNLOADS": "never"},
    )
    script = """from pathlib import Path
from mcp.server.mcpserver import MCPServer
assert Path("pyproject.toml").is_file()
app = MCPServer("test")
@app.tool()
def ping_uv() -> str:
    return "pong"
app.run("stdio")
"""
    server = install(write_bundle(tmp_path, spec, script=script))
    server["enabled"] = True
    manager = MCPManager([server])
    try:
        await manager.connect_all()
        assert [tool["name"] for tool in manager.get_tools()] == ["ping_uv"]
    finally:
        await manager.close_all()
