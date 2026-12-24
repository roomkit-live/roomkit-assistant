"""Check the metadata used by both macOS builds, including on non-Mac CI hosts."""

import json
import plistlib
import runpy
import struct
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "macos_info.py"


def test_macos_privacy_and_version(tmp_path):
    app = tmp_path / "roomkit assistant.app"
    info = app / "Contents" / "Info.plist"
    info.parent.mkdir(parents=True)
    info.write_bytes(plistlib.dumps({"CFBundleExecutable": "roomkit assistant"}))
    command = [sys.executable, str(SCRIPT), str(app)]
    subprocess.run(command, check=True)
    subprocess.run([*command, "--check"], check=True)
    metadata = plistlib.loads(info.read_bytes())
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert metadata["CFBundleExecutable"] == "roomkit assistant"
    assert metadata["CFBundleIdentifier"] == "com.roomkit.assistant"
    assert metadata["CFBundleVersion"] == metadata["CFBundleShortVersionString"] == version
    assert metadata["LSMinimumSystemVersion"] == "26.0"
    for service in ("Calendars", "Reminders"):
        for scope in ("", "FullAccess"):
            assert metadata[f"NS{service}{scope}UsageDescription"].strip()

    metadata["LSMinimumSystemVersion"] = "13.0"
    del metadata["NSRemindersFullAccessUsageDescription"]
    info.write_bytes(plistlib.dumps(metadata))
    with pytest.raises(subprocess.CalledProcessError) as failure:
        subprocess.run([*command, "--check"], check=True, capture_output=True, text=True)
    assert "NSRemindersFullAccessUsageDescription" in failure.value.stderr
    assert "LSMinimumSystemVersion" in failure.value.stderr
    assert plistlib.loads(info.read_bytes()) == metadata


def test_the_signed_app_may_ask_for_what_it_declares():
    """The release is signed with the hardened runtime: macOS refuses these
    without asking when the entitlement is missing. Reminders need none."""
    granted = plistlib.loads((ROOT / "entitlements.plist").read_bytes())
    declared = runpy.run_path(str(SCRIPT))["USAGE"]
    for usage, entitlement in {
        "NSCalendarsFullAccessUsageDescription": "personal-information.calendars",
        "NSMicrophoneUsageDescription": "device.audio-input",
        "NSCameraUsageDescription": "device.camera",
        "NSAppleEventsUsageDescription": "automation.apple-events",
    }.items():
        assert usage in declared
        assert granted.get("com.apple.security." + entitlement) is True, entitlement


def test_macos_build_and_distribution_target_tahoe():
    cask = (ROOT / "packaging/homebrew/roomkit-assistant.rb").read_text()
    assert "depends_on arch: :arm64" in cask
    assert "depends_on macos: :tahoe" in cask
    sync = (ROOT / "scripts/sync_desktop.sh").read_text()
    assert "MACOSX_DEPLOYMENT_TARGET=26.0" in sync
    build = (ROOT / ".github/workflows/build.yml").read_text()
    assert "- os: macos-26" in build
    assert "runs-on: macos-26" in build
    assert "macos-26" in (ROOT / ".github/workflows/release.yml").read_text()


def test_the_disk_image_shows_where_to_drag_the_app():
    package = (ROOT / "scripts/package_macos.sh").read_text()
    assert 'dmgbuild -s packaging/macos/dmg.json "roomkit assistant" "$dmg"' in package
    assert 'app="dist/roomkit assistant.app"' in package
    layout = json.loads((ROOT / "packaging/macos/dmg.json").read_text())
    app, folder = layout["contents"]
    assert (app["type"], app["path"]) == ("file", "dist/roomkit assistant.app")
    assert (folder["type"], folder["path"]) == ("link", "/Applications")
    assert app["x"] < folder["x"] and app["y"] == folder["y"]
    size = (layout["window"]["size"]["width"], layout["window"]["size"]["height"])
    background = ROOT / layout["background"]
    for path, scale in ((background, 1), (background.with_stem(background.stem + "@2x"), 2)):
        width, height = struct.unpack(">II", path.read_bytes()[16:24])
        assert (width, height) == (size[0] * scale, size[1] * scale)


def test_mac_publication_requires_notarization():
    workflow = (ROOT / ".github/workflows/build.yml").read_text()
    local = (ROOT / "scripts/build_app.sh").read_text()
    assert "bash scripts/package_macos.sh" in workflow and "bash scripts/package_macos.sh" in local
    upload = workflow.split("- name: Upload to release", 1)[1].split("uses:", 1)[0]
    assert "runner.os != 'macOS' || steps.macos.outputs.notarized == 'true'" in upload
