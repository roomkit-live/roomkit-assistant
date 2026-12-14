"""Local playback and album covers. The model can supply metadata, never a command."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from urllib.parse import urlsplit

from roomkit_assistant import desktop_tools
from roomkit_assistant.cards.music.model import MusicCard, parse_card

_ACTIONS = ("previous", "play_pause", "next")
_PLAYERS = {"spotify": "Spotify", "music": "Apple Music", "apple music": "Apple Music"}
# Use the players' scripting dictionaries, only for apps already running. Text
# from a track or the model never becomes executable script. Target the exact
# player that supplied a snapshot, even if another app takes the media keys.
_PLAYER = """
ObjC.import("AppKit")
function optional(read) {
    try { return read() } catch (_) { return undefined }
}
function run(argv) {
    const source = argv[0], action = argv[1]
    let paused = null
    const players = [["Spotify", "com.spotify.client"], ["Apple Music", "com.apple.Music"]]
    for (const [name, bundle] of players) {
        if (source && name !== source) continue
        const running = $.NSRunningApplication.runningApplicationsWithBundleIdentifier(bundle)
        if (!Number(running.count)) continue
        const app = Application(bundle)
        if (action) {
            if (action === "play_pause") app.playpause()
            if (action === "previous") app.previousTrack()
            if (action === "next") app.nextTrack()
            return "true"
        }
        const state = app.playerState()
        if (state !== "playing" && state !== "paused") continue
        const track = app.currentTrack
        const title = optional(() => track.name())
        if (!title) continue
        const data = {
            source: name, title: title, playing: state === "playing",
            album: optional(() => track.album()), artist: optional(() => track.artist()),
            duration: optional(() => track.duration()),
            position: optional(() => app.playerPosition())
        }
        if (name === "Spotify") data.artwork = optional(() => track.artworkUrl())
        if (data.playing) return JSON.stringify(data)
        paused = data
    }
    return JSON.stringify(paused)
}
"""
_MUSIC_COVER = """
if application id "com.apple.Music" is running then
    tell application id "com.apple.Music"
        return raw data of artwork 1 of current track
    end tell
end if
"""
_MAX_BYTES = 2 * 1024 * 1024


def can_follow(source: str) -> bool:
    return sys.platform == "darwin" and (not source or source.casefold() in _PLAYERS)


def _script(language: str, script: str, *args: str) -> str:
    result = subprocess.run(
        ["/usr/bin/osascript", "-l", language, "-e", script, *args],
        capture_output=True,
        timeout=6,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _mac_player(source: str, action: str = "") -> MusicCard | None:
    name = _PLAYERS[source.casefold()] if source else ""
    if action and (not name or action not in _ACTIONS):
        raise ValueError("Unknown music control")
    response = json.loads(_script("JavaScript", _PLAYER, name, action))
    if action:
        if response is not True:
            raise OSError("Player closed")
        return None
    if not response:
        return None
    data = {k: v for k, v in response.items() if v is not None}
    # Spotify reports milliseconds, Music reports seconds.
    if data.get("source") == "Spotify" and "duration" in data:
        data["duration"] /= 1000
    return parse_card({"type": "music", "data": data})


async def snapshot(source: str) -> MusicCard | None:
    return await asyncio.to_thread(_mac_player, source)


async def control(action: str, player: str) -> None:
    """An empty player means the system's media keys, independent of a Live session."""
    if action not in _ACTIONS:
        raise ValueError("Unknown music control")
    if player:
        await asyncio.to_thread(_mac_player, player, action)
    else:
        await desktop_tools.call_desktop_tool("media_control", {"action": action})


def _music_artwork() -> bytes:
    # AppleScript prints raw data as «data JPEG...», with a four-byte type.
    value = _script("AppleScript", _MUSIC_COVER)
    if value.startswith("«data ") and value.endswith("»") and len(value) < 2 * _MAX_BYTES + 12:
        return bytes.fromhex(value[10:-1])
    return b""


def cover_url(value: str) -> bool:
    """Only fetch known image hosts, without credentials, custom ports or redirects."""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    return parsed.scheme == "https" and bool(
        re.fullmatch(
            r"i\.scdn\.co|[a-z0-9-]+\.mzstatic\.com|lh3\.googleusercontent\.com|"
            r"i\.ytimg\.com|e-cdns-images\.dzcdn\.net|resources\.tidal\.com",
            parsed.netloc.lower(),
        )
    )


async def artwork(url: str, *, apple_music: bool) -> bytes:
    if apple_music and not url:
        return await asyncio.to_thread(_music_artwork)
    if not cover_url(url):
        return b""

    import httpx

    from roomkit_assistant.cleanup import app_sockets

    async with (
        asyncio.timeout(8),
        app_sockets(),
        httpx.AsyncClient(timeout=5) as client,
        client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response,
    ):
        if response.status_code != 200:
            return b""
        body = bytearray()
        async for chunk in response.aiter_raw():
            body.extend(chunk)
            if len(body) > _MAX_BYTES:
                return b""
        return bytes(body)
