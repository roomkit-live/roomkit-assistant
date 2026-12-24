"""The Windows installer takes the folder the build makes, and the release carries it."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = (ROOT / "packaging/windows/installer.iss").read_text()
WORKFLOW = (ROOT / ".github/workflows/build.yml").read_text()


def _setup(key: str) -> str:
    (value,) = re.findall(rf"^{key}=(.+)$", SCRIPT, re.MULTILINE)
    return str(value)


def test_an_update_finds_the_installed_version():
    # Another AppId would install a second copy beside the first.
    assert _setup("AppId") == "{{32C3D182-D563-47B7-8D40-9407218CCAD7}"


def test_it_installs_for_the_user_without_an_administrator():
    assert _setup("PrivilegesRequired") == "lowest"
    assert _setup("DefaultDirName") == r"{autopf}\{#AppName}"


def test_it_takes_the_app_the_workflow_builds():
    assert '#define AppName "roomkit assistant"' in SCRIPT
    assert r'#define Source "..\..\dist\roomkit assistant"' in SCRIPT
    assert '"--name", "roomkit assistant",' in WORKFLOW
    assert (ROOT / "assets/icon.ico").is_file()


def test_the_previous_versions_modules_go_before_the_new_ones_come():
    (removed,) = re.findall(r"\[InstallDelete\]\n(?:;.*\n)*(.+)", SCRIPT)
    assert removed == r'Type: filesandordirs; Name: "{app}\_internal"'


def test_the_release_carries_the_installer_once_it_was_tried():
    name = "${{ matrix.artifact }}-Setup.exe"
    assert _setup("OutputBaseFilename") == "roomkit-assistant-Windows-Setup"
    assert "artifact: roomkit-assistant-Windows\n" in WORKFLOW
    tried = WORKFLOW.index(f'check_windows_installer.ps1 "dist/{name}"')
    uploads = [m.start() for m in re.finditer(re.escape(f"  dist/{name}\n"), WORKFLOW)]
    assert len(uploads) == 2 and tried < uploads[0]
