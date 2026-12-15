"""Keep the current call visible without moving the user back on every update."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer

from roomkit_assistant.cards.carousel import CardCarousel
from roomkit_assistant.cards.phone.model import PhoneCard
from roomkit_assistant.cards.phone.view import PhoneButton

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
        if not self._engine.can_show_call(card):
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
        if self._view and self._view.data is card and self._view.current:
            self._engine.hang_up_card(card)

    def tick(self) -> None:
        if self._view and self._view.data.status == "answered":
            self._view.tick()

    def clear(self) -> None:
        self._expiry.stop()
        if self._view:
            self._carousel.remove("card:phone")
            self._view = None
