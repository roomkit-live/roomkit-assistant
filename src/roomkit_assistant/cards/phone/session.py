"""Bind touch controls to the original approved call and its trusted owner."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from roomkit_assistant.cards.phone.model import PhoneCard
from roomkit_assistant.engine_state import EngineState

if TYPE_CHECKING:
    from roomkit_assistant.phone_tools import PhoneTools


class CallSession:
    """The phone backend reserves one line per conversation before approval."""

    def __init__(self, phone: PhoneTools) -> None:
        self._phone = phone
        self._owner: Any = None
        self._call_id: str | None = None
        self.current: PhoneCard | None = None

    def approve(self, scope: Any, name: str, service: str) -> None:
        label = " ".join(name.split())[:96]
        if not label or not any(c.isalpha() for c in label):
            label = "Phone call"
        self._owner = scope
        self._call_id = None
        self.current = PhoneCard(
            label, {"sip": "SIP", "whatsapp": "WhatsApp"}.get(service, service)
        )

    def accepted(self, call_id: str) -> None:
        if self._owner is not None and self._call_id is None and self.current:
            self._call_id = call_id
            self._publish(self.current)

    def answered(self, scope: Any, call_id: str, picked_up: float) -> None:
        if (
            self._owner == scope
            and self._call_id == call_id
            and self.current
            and self.current.status == "accepted"
        ):
            self._publish(replace(self.current, status="answered", answered_at=picked_up))

    def ending(self, call_id: str) -> None:
        if self._call_id == call_id and self.current and self.current.active:
            self._publish(replace(self.current, status="ending", warning=""))

    def finished(self, scope: Any, result: dict) -> None:
        if not self.current or self._owner != scope or self._call_id != result["call_id"]:
            return
        card = replace(
            self.current,
            status=result["status"],
            duration=result.get("duration_seconds"),
            reply=result.get("reply") or "",
            warning=result.get("hangup_warning") or "",
        )
        self._owner = self._call_id = None
        self._publish(card)

    def _publish(self, card: PhoneCard) -> None:
        engine = self._phone.engine
        can_stop = card.status in ("accepted", "answered") and self._phone.allowed(
            "telephony_hangup"
        )
        self.current = replace(card, can_stop=can_stop)
        if engine._phone is self._phone and engine._room_id == self._phone.room:
            engine._safe_emit(engine.card_requested, self.current)

    async def hang_up(self, card: PhoneCard) -> None:
        """Never accept a call ID or a caller identity from the display."""
        from roomkit_tools import TelephonyHangupTool, TelephonyScope

        engine = self._phone.engine
        owner, call_id = self._owner, self._call_id
        if (
            card is not self.current
            or not card.can_stop
            or owner is None
            or not call_id
            or engine.state not in (EngineState.ACTIVE, EngineState.READY)
            or "show_card" in engine._disabled_tools
            or not self._phone.allowed("telephony_hangup")
        ):
            return
        self.ending(call_id)
        try:
            scope = TelephonyScope(owner.room_id, owner.caller_id, uuid4().hex)
            await TelephonyHangupTool(self._phone.backend).call({"call_id": call_id}, scope=scope)
        except Exception:
            if self._call_id == call_id:
                self._publish(replace(card, warning="Could not hang up"))
