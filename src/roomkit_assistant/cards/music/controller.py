"""Own one music slot. A hidden card stops reading players without stopping playback."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from time import monotonic

from PySide6.QtCore import QObject, QTimer

from roomkit_assistant import desktop_tools
from roomkit_assistant.cards.carousel import CardCarousel
from roomkit_assistant.cards.music import player as music_player
from roomkit_assistant.cards.music.model import MusicCard
from roomkit_assistant.cards.music.view import MusicButton


class MusicCards(QObject):
    def __init__(self, carousel: CardCarousel) -> None:
        super().__init__(carousel)
        self._carousel = carousel
        self._view: MusicButton | None = None
        self._hidden = False
        self._controls = False
        self._player = self._source = self._message = ""
        self.track = MusicCard()
        self._art_key: tuple[str, ...] = ()
        self._read: asyncio.Task | None = None
        self._art: asyncio.Task | None = None
        self._command: asyncio.Task | None = None
        self._next_read = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

    def show(self, card: MusicCard, off: frozenset[str]) -> None:
        if "show_card" in off:
            return
        self._hidden = False
        create = self._view is None
        if self._view is None:
            self._view = MusicButton(self._carousel)
            self._view.dismissed.connect(self.hide)
            self._view.command.connect(self.send)
            self._view.visibility.connect(self._visibility)
        self._cancel_work()
        self._controls = "media_control" not in off and desktop_tools.serves("media_control")
        self._source = card.source
        self._player = self._message = ""
        self._next_read = 0
        self._apply(card)
        if create:
            self._carousel.add(card.id, self._view, select=True)
        else:
            self._carousel.reveal(card.id)
            self._tick()

    def control(self, action: str, off: frozenset[str]) -> dict:
        """Reveal the existing track or open the local player without sending a media key."""
        if action == "reopen":
            if self._view is None:
                self.show(MusicCard(), off)
            else:
                self._carousel.reveal(MusicCard.id, center=True)
        display = self._carousel.display_state(MusicCard.id)
        if self._view is None and not self._hidden:
            display = "missing"
        return {
            "id": MusicCard.id,
            "display": display,
            "visible": self._view is not None and self._view.isVisible(),
            "playback_changed": False,
        }

    def media_key(self, action: str) -> None:
        if self._view is not None:
            self.key_sent(action)
        elif not self._hidden:
            self.show(MusicCard(), frozenset())

    def hide(self) -> None:
        self._hidden = True
        if self._view is not None:
            self._cancel_work()
            self._carousel.remove(MusicCard.id)
            self._view = None
            self._art_key = ()
            self.track = MusicCard()

    def _apply(self, track: MusicCard) -> None:
        self.track = track
        self._render()

    def _render(self) -> None:
        if self._view is not None:
            self._view.display(
                self.track, self._player, self._message, self._controls, self._command is not None
            )

    def _visibility(self, visible: bool) -> None:
        if visible:
            self._next_read = 0
            self._timer.start()
            self._tick()
        else:
            self._timer.stop()
            self._cancel_reads()

    def _cancel_reads(self) -> None:
        if self._read is not None:
            self._read.cancel()
            self._read = None
        if self._art is not None:
            self._art.cancel()
            self._art = None
            self._art_key = ()

    def _cancel_work(self) -> None:
        self._cancel_reads()
        if self._command is not None:
            self._command.cancel()
            self._command = None

    def _tick(self) -> None:
        if self._view is None or not self._view.isVisible():
            return
        if self.track.playing and self.track.position is not None:
            self._view.update()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if (
            self._controls
            and self._read is None
            and self._command is None
            and monotonic() >= self._next_read
            and music_player.can_follow(self._source)
        ):
            self._read = loop.create_task(self._refresh())
        self._load_cover(loop)

    async def _refresh(self) -> None:
        try:
            track = await music_player.snapshot(self._source)
        except Exception:
            if self._view is None or self._read is not asyncio.current_task():
                return
            # Permission refused or the player is unresponsive. Never retry a
            # control with a system key: it could affect a different player.
            self._next_read = monotonic() + 30
            if self._player:
                self._message = "Player unavailable"
                self._apply(replace(self.track, position=self._view.position(), playing=None))
        else:
            if self._view is None or self._read is not asyncio.current_task():
                return
            self._next_read = monotonic() + (3 if track and track.playing else 6)
            if track:
                self._player = track.source
                self._message = ""
                self._apply(track)
                self._load_cover(asyncio.get_running_loop())
            elif self._player:
                self._message = "Playback stopped"
                self._apply(MusicCard(source=self._player))
                self._load_cover(asyncio.get_running_loop())
        finally:
            if self._read is asyncio.current_task():
                self._read = None

    def _load_cover(self, loop: asyncio.AbstractEventLoop) -> None:
        track = self.track
        apple = self._player == "Apple Music" and bool(track.title)
        key = (track.artwork,) if track.artwork else (track.album, track.title) if apple else ()
        if key == self._art_key:
            return
        self._art_key = key
        if self._view is not None:
            self._view.set_cover()
        if self._art is not None:
            self._art.cancel()
        if key:
            self._art = loop.create_task(self._fetch_cover(track.artwork, apple))

    async def _fetch_cover(self, url: str, apple: bool) -> None:
        try:
            data = await music_player.artwork(url, apple_music=apple)
            if data and self._view is not None and self._art is asyncio.current_task():
                self._view.set_cover(data)
        except Exception:
            pass  # A missing cover leaves the record illustration in place.
        finally:
            if self._art is asyncio.current_task():
                self._art = None

    def send(self, action: str) -> None:
        if (
            self._view is None
            or not self._view.current
            or not self._controls
            or not self._view.isVisible()
            or self._command is not None
        ):
            return
        self._cancel_reads()
        self._command = asyncio.get_running_loop().create_task(self._send(action, self._player))
        self._render()

    async def _send(self, action: str, player: str) -> None:
        try:
            await music_player.control(action, player)
        except Exception:
            if self._command is asyncio.current_task():
                self._message = "Control unavailable"
        else:
            if self._command is asyncio.current_task():
                self.key_sent(action)
        finally:
            if self._command is asyncio.current_task():
                self._command = None
                self._render()
                self._tick()

    def key_sent(self, action: str) -> None:
        if self._view is None:
            return
        self._cancel_reads()
        self._message = ""
        self._next_read = 0
        # A media key confirms dispatch only. Don't report a guessed track or state.
        if action == "play_pause":
            self._apply(replace(self.track, position=self._view.position(), playing=None))
        else:
            self._apply(MusicCard(source=self.track.source))
            self._view.set_cover()
            self._art_key = ()
        self._tick()
