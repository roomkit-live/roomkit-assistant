#!/usr/bin/env bash
# Finish the PyInstaller bundle identically in local builds and GitHub Actions.
set -euo pipefail
cd "$(dirname "$0")/.."
app="dist/roomkit assistant.app"
dmg=${1:-dist/roomkit-assistant.dmg}
identity=${CODESIGN_IDENTITY:--}

uv run --no-sync python scripts/macos_info.py "$app"
if [[ "$identity" == "-" ]]; then
    codesign --force --deep --sign - --entitlements entitlements.plist "$app"
else
    # PyInstaller already signed the nested binaries. Re-sign after editing Info.plist.
    codesign --force --options runtime --timestamp --entitlements entitlements.plist \
        --sign "$identity" "$app"
fi
codesign --verify --deep --strict "$app"

notary=()
if [[ -n "${APPLE_NOTARY_PROFILE:-}" ]]; then
    notary=(--keychain-profile "$APPLE_NOTARY_PROFILE")
elif [[ -n "${APPLE_ID:-}" && -n "${APPLE_PASSWORD:-}" && -n "${APPLE_TEAM_ID:-}" ]]; then
    notary=(--apple-id "$APPLE_ID" --password "$APPLE_PASSWORD" --team-id "$APPLE_TEAM_ID")
fi
notarize() {
    xcrun notarytool submit "$1" "${notary[@]}" --wait
}
if [[ "$identity" != "-" && ${#notary[@]} -gt 0 ]]; then
    archive="dist/roomkit-assistant-notarize.zip"
    ditto -c -k --keepParent "$app" "$archive"
    notarize "$archive"
    unlink "$archive"
    xcrun stapler staple "$app"
    xcrun stapler validate "$app"
fi

# The window shows the app next to the Applications folder. Paths in dmg.json
# are relative to the repository. Spotlight may still hold the fresh bundle open.
for attempt in 1 2 3 4 5; do
    if uv run --no-sync dmgbuild -s packaging/macos/dmg.json "roomkit assistant" "$dmg"; then
        break
    fi
    if [[ "$attempt" == 5 ]]; then exit 1; fi
    sleep 15
done
if [[ "$identity" != "-" && ${#notary[@]} -gt 0 ]]; then
    codesign --force --timestamp --sign "$identity" "$dmg"
    notarize "$dmg"
    xcrun stapler staple "$dmg"
    xcrun stapler validate "$dmg"
    spctl --assess --type execute "$app"
    if [[ -n "${GITHUB_OUTPUT:-}" ]]; then echo "notarized=true" >> "$GITHUB_OUTPUT"; fi
else
    echo "Development DMG only. No notarized macOS asset will be published."
fi
