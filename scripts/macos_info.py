"""Prepare or verify the release app's identity and macOS privacy declarations."""

import argparse
import plistlib
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CALENDAR = "RoomKit Assistant reads calendar events for agenda requests and approved briefings."
REMINDERS = "RoomKit Assistant reads open reminders when you ask about them."
USAGE = {
    "NSCalendarsFullAccessUsageDescription": CALENDAR,
    "NSCalendarsUsageDescription": CALENDAR,
    "NSRemindersFullAccessUsageDescription": REMINDERS,
    "NSRemindersUsageDescription": REMINDERS,
    "NSMicrophoneUsageDescription": "RoomKit Assistant uses the mic for voice conversations.",
    "NSCameraUsageDescription": (
        "RoomKit Assistant takes photos you attach to messages or ask the assistant to take."
    ),
    "NSAudioCaptureUsageDescription": (
        "When enabled, RoomKit Assistant uses audio from other apps to reduce echo during "
        "wake word detection, lower playback during Live or hear a call you join."
    ),
    "NSLocalNetworkUsageDescription": (
        "RoomKit Assistant looks for devices when you enable network tools or events."
    ),
    "NSAppleEventsUsageDescription": (
        "RoomKit Assistant reads your Inbox when you enable Apple Mail, controls music "
        "and checks the active browser tab for sites you select in Desktop context."
    ),
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    required = {
        "CFBundleIdentifier": "com.roomkit.assistant",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "LSMinimumSystemVersion": "26.0",
        **USAGE,
    }
    path = args.app / "Contents" / "Info.plist"
    if not args.check:
        info = plistlib.loads(path.read_bytes())
        path.write_bytes(plistlib.dumps(info | required))
    info = plistlib.loads(path.read_bytes())
    errors = [key for key, value in required.items() if not value or info.get(key) != value]
    if errors:
        raise SystemExit("Incorrect bundle metadata: " + ", ".join(errors))


if __name__ == "__main__":
    main()
