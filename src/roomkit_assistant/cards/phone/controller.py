"""Keep the current call visible without moving the user back on every update."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer

from roomkit_assistant.cards.carousel import CardCarousel
from roomkit_assistant.cards.phone.model import PhoneCard
from roomkit_assistant.cards.phone.view import PhoneButton
from roomkit_assistant.engine_state import EngineState

if TYPE_CHECKING:
    from roomkit_assistant.engine import Engine


class PhoneCards(QObject):
    def __init__(self, carousel: CardCarousel, engine: Engine) -> None:
        super().__init__(carousel)
        self._carousel = carousel
        self._engine = engine
        self._view: PhoneButton | None = None
        self._expiry = QTimer(self)
        self._expiry.setSingleShot(True)
        self._expiry.setInterval(120_000)
        self._expiry.timeout.connect(self.clear)

    def show(self, card: PhoneCard) -> None:
        engine = self._engine
        phone = engine._phone
        if (
            phone is None
            or phone.cards.current is not card
            or phone.room != engine._room_id
            or engine.state not in (EngineState.ACTIVE, EngineState.READY)
            or engine.in_call
            or {"show_card", "telephony_call"} & engine._disabled_tools
        ):
            return
        self._expiry.stop()
        if self._view is None:
            view = self._view = PhoneButton(self._carousel)
            view.stop.connect(self._stop)
            view.dismissed.connect(self.clear)
            view.interacted.connect(self._report_opened)
            view.display(card)
            self._carousel.add("card:phone", view, select=True)
        else:
            self._view.display(card)
            if card.status == "accepted" and not card.warning:
                self._carousel.reveal("card:phone", center=True)
        if not card.active:
            self._expiry.start()

    def _report_opened(self) -> None:
        if self._view and self._view.report.isHidden():
            self._expiry.start()
        else:
            self._expiry.stop()

    def _stop(self, card: PhoneCard) -> None:
        phone = self._engine._phone
        if phone and self._view and self._view.data is card and self._view.current:
            self._engine._create_owned_task(phone.cards.hang_up(card), name="phone_card_hangup")

    def tick(self) -> None:
        if self._view and self._view.data.status == "answered":
            self._view.tick()

    def clear(self) -> None:
        self._expiry.stop()
        if self._view:
            self._carousel.remove("card:phone")
            self._view = None
