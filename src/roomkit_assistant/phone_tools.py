"""One outbound telephone line per personal session. Connections start after consent."""

from __future__ import annotations

import asyncio
import json
import re
import socket
from typing import Any

from roomkit_assistant import tool_catalog
from roomkit_assistant.phone_profiles import PhoneProfile, load_profiles, selected_profile
from roomkit_assistant.settings import (
    DEFAULT_PHONE_CODEC,
    DEFAULT_PHONE_DURATION,
    MAX_PHONE_DURATION,
    MIN_PHONE_DURATION,
    PHONE_INSTRUCTION_LIMIT,
    load_setting,
)

# Static RTP payload types accepted by SIPVoiceBackend.dial.
PHONE_CODECS = {"G722": 9, "PCMU": 0, "PCMA": 8}

PHONE_TOOLS = (
    "telephony_call",
    "telephony_get_call_status",
    "telephony_hangup",
    "telephony_send_dtmf",
    "telephony_blind_transfer",
)


class PhoneSetupError(ValueError):
    """A setup error safe to show to the owner without exposing the credentials."""


def suggested_from_uri(user: str, host: str) -> str:
    user, host = user.strip(), host.strip()
    if "@" in user:
        return f"sip:{user}"
    return f"sip:{user}@{host}" if user and host else ""


def valid_from_uri(uri: str) -> bool:
    """A bare SIP identity. No password, display name, tags or extra headers."""
    match = re.fullmatch(r"sip:[a-zA-Z0-9_.+*-]+@([a-zA-Z0-9.-]+)(?::([0-9]{1,5}))?", uri)
    if not match:
        return False
    host, port = match.groups()
    return (
        len(host) <= 253
        and all(
            label and len(label) <= 63 and not label.startswith("-") and not label.endswith("-")
            for label in host.split(".")
        )
        and (port is None or 1 <= int(port) <= 65535)
    )


def resolve(contacts: str, contact: str | None, number: str | None) -> str:
    """Resolve only directory names or explicit international numbers."""
    from roomkit_tools import AccessRefusedError

    if contact is not None:
        matches = []
        for row in contacts.splitlines():
            name, sep, value = row.partition("=")
            if sep and name.strip().casefold() == contact.strip().casefold():
                matches.append(value.strip())
        if len(matches) != 1:
            raise AccessRefusedError("Contact missing or ambiguous. Ask for the full number.")
        number = matches[0]
    pattern = r"(?:\+[1-9][0-9]{1,14}|[0-9]{1,12})" if contact else r"\+[1-9][0-9]{1,14}"
    if not number or not re.fullmatch(pattern, number):
        raise AccessRefusedError("Invalid phone destination")
    return number


async def confirm(
    action: str, destination: str, goal: str, profiles: tuple[PhoneProfile, ...] = ()
) -> bool | PhoneProfile:
    """A real user decision, outside the model conversation. Default to cancel."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QApplication,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QLabel,
        QMessageBox,
        QVBoxLayout,
    )

    if QApplication.instance() is None:
        return False
    box: QDialog
    if profiles:
        box = QDialog(QApplication.activeWindow())
        box.setWindowTitle("Make phone call")
        layout = QVBoxLayout(box)
        for text in (f"Call {destination}?", goal, "Phone agent for this call"):
            caption = QLabel()
            caption.setTextFormat(Qt.TextFormat.PlainText)
            caption.setWordWrap(True)
            caption.setText(text)
            layout.addWidget(caption)
        choice = QComboBox()
        choice.setAccessibleName("Phone agent for this call")
        choice.setObjectName("phone_call_profile")
        for profile in profiles:
            title = profile.name or "Conversation"
            if profile.provider:
                title += f" · {profile.model} · {profile.voice}"
            choice.addItem(title)
        layout.addWidget(choice)
        actions = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        call_button = actions.button(QDialogButtonBox.StandardButton.Ok)
        call_button.setText("Call")
        call_button.setAutoDefault(False)
        actions.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        actions.accepted.connect(box.accept)
        actions.rejected.connect(box.reject)
        layout.addWidget(actions)
        yes = QDialog.DialogCode.Accepted.value
    else:
        box = QMessageBox(QApplication.activeWindow())
        box.setWindowTitle("Transfer phone call" if action == "transfer" else "Make phone call")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(("Transfer to " if action == "transfer" else "Call ") + destination + "?")
        box.setInformativeText(goal)
        buttons = QMessageBox.StandardButton
        box.setStandardButtons(buttons.Yes | buttons.Cancel)
        box.setDefaultButton(buttons.Cancel)
        yes = buttons.Yes.value
    decision: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
    box.finished.connect(
        lambda code: None if decision.done() else decision.set_result(code == yes)
    )
    box.open()
    try:
        async with asyncio.timeout(45):
            if not await decision:
                return False
            return profiles[choice.currentIndex()] if profiles else True
    except TimeoutError:
        return False
    finally:
        box.close()
        box.deleteLater()


def call_report(info: dict, details: dict) -> dict:
    """Keep the adapter's terminal status authoritative, even during cancellation."""
    status = info["status"]
    connected = details.get("connected")
    if status in {"busy", "no_answer", "rejected"}:
        connected = False
    elif status in {"completed", "no_reply", "transferred"}:
        connected = True
    ended_by = {
        "cancelled": "owner",
        "transferred": "transfer",
        "failed": "error",
        "unknown": "unknown",
    }.get(status, details.get("ended_by"))
    has_reply = status == "completed" and bool(info.get("reply"))
    return {
        **info,
        "goal": details.get("goal"),
        "profile": details.get("profile"),
        "connected": connected,
        "duration_seconds": details.get("duration_seconds") if connected else None,
        "ended_by": ended_by,
        "recipient_turns": details.get("recipient_turns", 0),
        "reply_source": details.get("reply_source", "unknown") if has_reply else "none",
        "availability": details.get("availability", []) if has_reply else [],
        "callback_request": details.get("callback_request") if has_reply else None,
    }


class PhoneTools:
    """Bind the tools to the original engine session, including asynchronous reports."""

    def __init__(self, engine: Any, settings: dict, off: frozenset[str]) -> None:
        from aiortp.codecs import get_codec
        from aiosipua import SipDigestAuth
        from roomkit.voice.backends import SIPVoiceBackend
        from roomkit_tools import (
            TelephonyBlindTransfer,
            TelephonyBlindTransferTool,
            TelephonyCall,
            TelephonyCallTool,
            TelephonyGetCallStatus,
            TelephonyGetCallStatusTool,
            TelephonyHangup,
            TelephonyHangupTool,
            TelephonySendDtmf,
            TelephonySendDtmfTool,
        )
        from roomkit_tools.roomkit_telephony import RoomKitTelephonyBackend

        host = settings["phone_host"].strip()
        user = settings.get("phone_user", "").strip()
        port = int(settings["phone_port"])
        password = settings.get("phone_password", "")
        identity = settings.get("phone_from_uri", "")
        if settings.get("phone_auto_from_uri", not identity):
            identity = suggested_from_uri(user, host)
        if not valid_from_uri(identity):
            raise PhoneSetupError(
                "Check the SIP identity (From URI) in Phone → Advanced settings."
            )
        codec = PHONE_CODECS.get(settings.get("phone_codec", DEFAULT_PHONE_CODEC))
        if codec is None:
            raise PhoneSetupError("Choose a supported codec in Phone → Advanced settings.")
        if (
            not re.fullmatch(r"[A-Za-z0-9.-]+", host)
            or (user and not re.fullmatch(r"[A-Za-z0-9_.+@-]+", user))
            or (password and not user)
            or not 1 <= port <= 65535
        ):
            raise PhoneSetupError("Check the SIP server, port and username.")
        try:
            # Verify the encoder before an INVITE can leave this app.
            get_codec(codec)
        except ImportError as exc:
            raise PhoneSetupError(
                "G722 is unavailable. Install the SIP component or choose PCMU or PCMA."
            ) from exc
        self.max_duration = int(settings.get("phone_max_duration", DEFAULT_PHONE_DURATION))
        if not MIN_PHONE_DURATION <= self.max_duration <= MAX_PHONE_DURATION:
            raise PhoneSetupError("Check the maximum call duration in Phone settings.")
        try:
            self.default_profile = selected_profile(settings)
        except ValueError as exc:
            raise PhoneSetupError(str(exc)) from exc
        self.profile = self.default_profile
        self.profiles = (self.default_profile,) + tuple(
            profile
            for profile in load_profiles(settings).values()
            if profile.name != self.default_profile.name
            and len(profile.instructions.strip()) <= PHONE_INSTRUCTION_LIMIT
        )
        self.engine = engine
        self.room = engine._room_id
        self.authority = f"{host}:{port}"
        self.contacts = settings["phone_contacts"]
        self._active_approvals: set[asyncio.Task[bool | PhoneProfile]] = set()
        self._reports: set[str] = set()
        self.endings: dict[Any, dict[str, Any]] = {}
        self._results: dict[str, str] = {}
        self._hooked = False
        transfers = hasattr(SIPVoiceBackend, "blind_transfer")

        async def create_line() -> tuple[Any, dict[str, Any]]:
            # asyncio's datagram transport requires a numeric peer address.
            # A connected UDP socket selects the routed interface without sending.
            addresses = await asyncio.get_running_loop().getaddrinfo(
                host, port, family=socket.AF_INET, type=socket.SOCK_DGRAM
            )
            proxy = addresses[0][4]
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
                route.connect(proxy)
                local = route.getsockname()
            voice = self._voice_settings()
            live = (
                voice.get("conversation_mode", "realtime") == "realtime"
                and voice.get("provider") == "openai_live"
            )
            # GPT-Live emits roughly 100 ms at a time, close to real time.
            # Keep two chunks locally with only one frame of RTP lead.
            line = SIPVoiceBackend(
                local_sip_addr=local,
                local_rtp_ip=local[0],
                playout=live,
                pacer_prebuffer_ms=220 if live else 80,
                pacer_jitter_headroom_ms=20 if live else 60,
            )
            return line, {
                "proxy_addr": proxy,
                "from_uri": identity,
                "codec": codec,
                "auth": SipDigestAuth(username=user, password=password) if password else None,
            }

        self.backend = RoomKitTelephonyBackend(
            room_id=self.room,
            create_line=create_line,
            authorize=self.authorize,
            create_voice_agent=self.voice_agent,
            on_result=self.report,
            transfers=transfers,
            max_duration=self.max_duration,
        )
        backend = self.backend
        adapters: list[Any] = [
            TelephonyCall(TelephonyCallTool(backend)),
            TelephonyGetCallStatus(TelephonyGetCallStatusTool(backend)),
            TelephonyHangup(TelephonyHangupTool(backend)),
            TelephonySendDtmf(TelephonySendDtmfTool(backend)),
        ]
        if transfers:
            adapters.append(TelephonyBlindTransfer(TelephonyBlindTransferTool(backend)))
        self.tools = {
            item.definition["name"]: item
            for item in adapters
            if item.definition["name"] not in off
        }

    def allowed(self, name: str) -> bool:
        disabled = tool_catalog.disabled_tools(
            {tool_catalog.SETTING: load_setting(tool_catalog.SETTING)}
        )
        return (
            self.engine._phone is self
            and not self.engine.in_call
            and self.engine._room_id == self.room
            and name in self.tools
            and name not in disabled
            and load_setting("phone_enabled") is True
        )

    async def authorize(
        self, scope: Any, action: str, contact: str | None, phone_number: str | None, goal: str
    ) -> str:
        from roomkit_tools import AccessRefusedError

        name = "telephony_call" if action == "dial" else "telephony_blind_transfer"
        destination = resolve(self.contacts, contact, phone_number)
        if not self.allowed(name) or scope.room_id != self.room:
            raise AccessRefusedError("Phone access has ended")
        choices = self.profiles if action == "dial" and len(self.profiles) > 1 else ()
        approval = asyncio.create_task(
            confirm(action, f"{destination} via {self.authority}", goal, choices)
            if choices
            else confirm(action, f"{destination} via {self.authority}", goal)
        )
        self._active_approvals.add(approval)
        try:
            approved = await approval
            if not approved or not self.allowed(name):
                raise AccessRefusedError("Phone action declined")
            if action == "dial":
                self.profile = (
                    approved if isinstance(approved, PhoneProfile) else self.default_profile
                )
                # The trusted request scope is available even when line setup
                # fails before the voice agent receives its call ID.
                self.endings[scope] = {
                    "goal": goal,
                    "profile": self.profile.name or "Conversation",
                }
        finally:
            self._active_approvals.discard(approval)
        return f"sip:{destination}@{self.authority}"

    def _voice_settings(self) -> dict:
        # A text turn replaces conversation_mode and may override the LLM.
        # Take the saved voice settings independently for each call.
        settings = dict(self.engine._session_settings)
        if self.engine.is_text:
            settings["conversation_mode"] = load_setting("conversation_mode")
        return self.profile.apply(settings)

    @property
    def instructions(self) -> str:
        return self.profile.instructions.strip()

    def voice_agent(self, scope: Any, call_id: str, goal: str, line: Any) -> Any:
        from roomkit_assistant.phone_voice import voice_agent

        return voice_agent(self, scope, call_id, goal, line, self._voice_settings())

    async def call(self, name: str, arguments: dict) -> str:
        from roomkit.core.exceptions import ToolRefusedError
        from roomkit.tools.context import current_tool_room_id

        if not self.allowed(name) or current_tool_room_id() != self.room:
            raise ToolRefusedError("Phone access is unavailable")
        # Always let the adapter verify the call owner and request scope first.
        result = str(await self.tools[name].handler(name, arguments))
        if name == "telephony_get_call_status":
            return self._results.get(arguments["call_id"], result)
        return result

    async def report(self, scope: Any, info: dict) -> None:
        from roomkit import HookExecution, HookTrigger, WaitForIdle
        from roomkit.models import EventType, TextContent

        info = call_report(info, self.endings.pop(scope, {}))
        engine = self.engine
        session = engine._session_kit
        if engine._phone is not self or not session or engine._room_id != scope.room_id:
            return
        payload = json.dumps(info, ensure_ascii=False)
        self._results[info["call_id"]] = payload
        if engine.is_text and not self._hooked:

            @session.hook(HookTrigger.AFTER_BROADCAST, HookExecution.ASYNC)
            async def _phone_followup(event: Any, context: Any) -> None:
                if (
                    engine._phone is not self
                    or event.room_id != self.room
                    or not event.responds_to
                    or event.type != EventType.MESSAGE
                    or event.source.channel_id != "ai"
                    or not isinstance(event.content, TextContent)
                ):
                    return
                parent = await session.kit.store.get_event(event.responds_to)
                if (
                    parent
                    and parent.room_id == self.room
                    and parent.type == EventType.REPORT
                    and parent.metadata.get("report", {}).get("source") == "phone"
                ):
                    key = parent.metadata.get("phone_call")
                    if key in self._reports and engine._phone is self:
                        self._reports.remove(key)
                        engine.text_followup.emit(self.room, event.content.body)

            self._hooked = True
        if engine.is_text:
            self._reports.add(info["call_id"])
        realtime = not engine.is_text and engine._ai_channel is None
        voice = engine._session
        if realtime and voice is None:
            return
        outcome = await session.kit.deliver(
            self.room,
            payload,
            channel_id="voice" if not engine.is_text else None,
            session_id=voice.id if realtime else None,
            addressed_to=None if realtime else ["ai"],
            strategy=WaitForIdle(playback_timeout=6),
            report={"source": "phone", "kind": "call_ended"},
            metadata={"phone_call": info["call_id"]},
            idempotency_key=info["call_id"],
        )
        if outcome.status not in ("sent", "queued", "unknown") and engine._phone is self:
            self._reports.discard(info["call_id"])
            engine.session_notice.emit("Phone result available in call status.")

    async def close(self) -> None:
        for pending in tuple(self._active_approvals):
            pending.cancel()
        await self.backend.close()
        self.endings.clear()
        self._results.clear()
