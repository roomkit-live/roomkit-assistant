"""One outbound line per personal session. The owner approves each destination."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, Literal

from roomkit_assistant import tool_catalog, whatsapp_access
from roomkit_assistant.cards.phone.session import CallSession
from roomkit_assistant.message_backends import enabled_services
from roomkit_assistant.message_tools import SEND, MessageBackend, SendMessage
from roomkit_assistant.phone_contacts import (
    LOOKUP,
    Contact,
    PhoneChoice,
    PhoneRequest,
    WhatsAppContacts,
    saved_contacts,
)
from roomkit_assistant.phone_profiles import load_profiles, selected_profile
from roomkit_assistant.session_cleanup import SessionCleanup
from roomkit_assistant.settings import (
    DEFAULT_PHONE_CODEC,
    DEFAULT_PHONE_DURATION,
    MAX_PHONE_DURATION,
    MIN_PHONE_DURATION,
    PHONE_INSTRUCTION_LIMIT,
    load_setting,
)
from roomkit_assistant.tool_catalog import PHONE_TOOLS as PHONE_TOOLS
from roomkit_assistant.tool_events import ToolResult
from roomkit_assistant.whatsapp_accounts import CALLS, Slot, personal_slot

logger = logging.getLogger(__name__)

# Static RTP payload types accepted by SIPVoiceBackend.dial.
PHONE_CODECS = {"G722": 9, "PCMU": 0, "PCMA": 8}


@dataclass(frozen=True)
class PhoneLine:
    authority: str
    create: Callable[[], Awaitable[tuple[Any, dict[str, Any]]]]
    transfers: bool = False


class PhoneSetupError(ValueError):
    """A setup error safe to show to the owner without exposing the credentials."""


def whatsapp_device() -> Any:
    return linked_device(Slot.PRIMARY)


def linked_device(slot: Slot) -> Any:
    """Look up a locally paired device without opening a network connection."""
    from roomkit_assistant.paths import data_dir
    from roomkit_assistant.whatsapp_chat import chat_service

    try:
        from roomkit_providers.whatsapp.personal import WhatsAppDevice
    except (ImportError, OSError) as exc:
        raise PhoneSetupError(
            "Install roomkit-providers and restart Assistant to use WhatsApp Personal."
        ) from exc
    try:
        directory = data_dir() / slot.value
        if directory.is_symlink():
            raise OSError("Invalid device directory")
        name = "RoomKit Assistant" if slot is Slot.PRIMARY else "RoomKit Assistant 2"
        device = WhatsAppDevice(directory, device_name=name)
        return chat_service().for_slot(slot).shared_device(device)
    except (OSError, ValueError) as exc:
        raise PhoneSetupError("Cannot read the local WhatsApp device.") from exc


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


async def confirm(request: PhoneRequest) -> PhoneChoice | None:
    from roomkit_assistant.widgets.phone_dialog import choose_destination

    return await choose_destination(request)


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
        "transcript": details.get("transcript", []) if connected else [],
        "recipient_turns": details.get("recipient_turns", 0),
        "reply_source": details.get("reply_source", "unknown") if has_reply else "none",
        "availability": details.get("availability", []) if has_reply else [],
        "callback_request": details.get("callback_request") if has_reply else None,
    }


def _exception_types(exc: BaseException) -> str:
    """Log nested failure types without exception text, credentials or addresses."""
    if isinstance(exc, BaseExceptionGroup):
        return ", ".join(_exception_types(child) for child in exc.exceptions)
    return type(exc).__name__


class PhoneTools:
    """Bind the tools to the original engine session, including asynchronous reports."""

    def __init__(self, engine: Any, settings: dict, off: frozenset[str]) -> None:
        self.engine = engine
        self.room = engine._room_id
        self.cards = CallSession(self)
        self.contacts = saved_contacts(settings.get("phone_contacts", ""))
        self._approval: asyncio.Task[PhoneChoice | None] | None = None
        self._reports: set[str] = set()
        self.endings: dict[Any, dict[str, Any]] = {}
        self._results: dict[str, str] = {}
        self._call_rows: dict[str, str] = {}
        self._hooked = False
        self.lookup: WhatsAppContacts | None = None
        # Keep one RoomKit registry for ownership, deduplication and the single
        # active call. Only the approved service creates a line for that call.
        self.lines: dict[str, PhoneLine] = {}
        self._requested_service: ContextVar[str | None] = ContextVar("phone_service", default=None)
        self.transport: str | None = None
        self._call_services: dict[str, str] = {}
        self._closed = False
        self.backend: Any = None
        self.tools: dict[str, Any] = {}
        self.messages: SendMessage | None = None
        self._whatsapp_label = ""
        calls = settings.get("phone_enabled") is True
        self.whatsapp_slot = personal_slot(settings)
        self.whatsapp_grant = self.whatsapp_slot.raw(settings) if self.whatsapp_slot else ""
        whatsapp_calls = (
            calls
            and settings.get("whatsapp_enabled", True) is True
            and self.whatsapp_slot is not None
            and settings.get(self.whatsapp_slot.key(CALLS), self.whatsapp_slot is Slot.PRIMARY)
            is True
        )
        messages = enabled_services(settings, off)
        errors: list[str] = []
        device = None
        if self.whatsapp_slot and (whatsapp_calls or "whatsapp" in messages):
            try:
                device = self.whatsapp_slot.device()
            except PhoneSetupError as exc:
                errors.append(str(exc))
            else:
                if not whatsapp_access.personal(self.whatsapp_grant, device):
                    errors.append("Choose the role of the linked WhatsApp account again.")
                    device = None
                elif not device.label:
                    errors.append("Link WhatsApp in Communications → Configure WhatsApp.")
                    device = None
                else:
                    self._whatsapp_label = device.label
        self.whatsapp = device
        if calls:
            try:
                self._configure_calls(settings, off, device if whatsapp_calls else None, errors)
            except PhoneSetupError as exc:
                if not messages:
                    raise
                errors.append(str(exc))
        backends = {}
        for key, spec in messages.items():
            try:
                backend = spec.build(self)
            except PhoneSetupError as exc:
                errors.append(str(exc))
            else:
                if backend:
                    backends[key] = backend
        if backends:
            self.messages = SendMessage(self, backends)
            self.tools[SEND] = self.messages
        if not self.lines and not self.messages:
            problem = errors[0] if errors else "Enable a service in Integrations → Communications."
            raise PhoneSetupError(problem)
        if errors and ("sip" not in self.lines or messages.keys() != backends.keys()):
            engine.session_notice.emit(errors[0])
        if device and LOOKUP not in off and ("whatsapp" in self.lines or "whatsapp" in backends):
            self.lookup = WhatsAppContacts(self, device)
            self.tools[LOOKUP] = self.lookup

    def _configure_calls(
        self, settings: dict, off: frozenset[str], device: Any, errors: list[str]
    ) -> None:
        try:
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
        except ImportError as exc:
            raise PhoneSetupError(
                "Phone unavailable. Install roomkit-tools with telephony support and restart "
                "Assistant. See the outbound calls setup in the README."
            ) from exc

        self.max_duration = int(settings.get("phone_max_duration", DEFAULT_PHONE_DURATION))
        if not MIN_PHONE_DURATION <= self.max_duration <= MAX_PHONE_DURATION:
            raise PhoneSetupError("Check the maximum call duration in Communications → Calls.")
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
        if settings.get("phone_sip_enabled", True) and settings.get("phone_host"):
            try:
                self.lines["sip"] = self._sip_line(settings)
            except PhoneSetupError as exc:
                errors.insert(0, str(exc))
            except ImportError:
                errors.insert(0, "Install the SIP component to use the configured SIP line.")
            except (OSError, KeyError, TypeError, ValueError):
                errors.insert(0, "Check the SIP settings and installation.")
        if device:
            self.lines["whatsapp"] = self._whatsapp_line(device)
        if not self.lines:
            return
        transfers = any(line.transfers for line in self.lines.values())

        self.backend = RoomKitTelephonyBackend(
            room_id=self.room,
            create_line=self._create_line,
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
        ]
        if "sip" in self.lines:
            adapters.append(TelephonySendDtmf(TelephonySendDtmfTool(backend)))
        if transfers:
            adapters.append(TelephonyBlindTransfer(TelephonyBlindTransferTool(backend)))
        self.tools = {
            item.definition["name"]: item
            for item in adapters
            if item.definition["name"] not in off
        }

    def definitions(self) -> list[dict]:
        """Give both the live model and its delegated backend the actual service."""
        definitions = []
        for name, tool in self.tools.items():
            spec = {"type": "function", **tool.definition}
            if name == "telephony_call":
                services = " or ".join("SIP" if key == "sip" else "WhatsApp" for key in self.lines)
                spec["description"] = (
                    f"Place an outbound {services} voice call. Use service only if requested. "
                    "Otherwise omit service so the owner can choose when approving. "
                    "Never substitute another service. Pass the requested name directly as "
                    "contact or a +country-code number as phone_number. "
                    "Do not run a contact lookup first. The owner approves once in the dialog. "
                    "Wait for call_ended to learn the outcome. " + spec["description"]
                )
                schema = spec["parameters"]
                spec["parameters"] = {
                    **schema,
                    "properties": {
                        **schema["properties"],
                        "service": {
                            "type": ["string", "null"],
                            "enum": [*self.lines, None],
                            "description": "Explicitly requested service, otherwise null.",
                        },
                    },
                }
            if name in ("telephony_blind_transfer", "telephony_send_dtmf"):
                spec["description"] = "SIP calls only. " + spec["description"]
            if name == "telephony_get_call_status":
                spec["description"] += (
                    " After the call, read transcript for the full dialogue in order. "
                    "Use it for follow-up questions about the same call."
                )
            definitions.append(spec)
        return definitions

    def _whatsapp_line(self, device: Any) -> PhoneLine:
        async def create_line() -> tuple[Any, dict[str, Any]]:
            from roomkit_providers.whatsapp.personal import WhatsAppVoiceBackend

            line = WhatsAppVoiceBackend(
                device,
                can_dial=lambda: self.allowed("telephony_call") and self._enabled("whatsapp"),
            )
            return line, {}

        return PhoneLine(device.label, create_line)

    async def _create_line(self) -> tuple[Any, dict[str, Any]]:
        service = self.transport
        if not service or not self._enabled(service) or not self.allowed("telephony_call"):
            raise RuntimeError("Phone service is no longer available")
        return await self.lines[service].create()

    def _sip_line(self, settings: dict) -> PhoneLine:
        from aiortp.codecs import get_codec
        from aiosipua import SipDigestAuth
        from roomkit.voice.backends import SIPVoiceBackend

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

        return PhoneLine(f"{host}:{port}", create_line, transfers)

    def _enabled(self, service: str) -> bool:
        if service == "whatsapp":
            slot = self.whatsapp_slot
            return bool(
                slot
                and service in self.lines
                and load_setting("whatsapp_enabled") is True
                and slot.read(CALLS) is True
                and slot.permits_personal(self.whatsapp, self.whatsapp_grant)
            )
        return service in self.lines and load_setting(f"phone_{service}_enabled") is True

    def allowed(self, name: str) -> bool:
        if self._closed:
            return False
        calls = load_setting("phone_enabled") is True
        if name == SEND:
            if not self.messages or not any(b.enabled() for b in self.messages.backends.values()):
                return False
        elif name == LOOKUP:
            if not (calls and self._enabled("whatsapp")) and not (
                self.messages
                and "whatsapp" in self.messages.backends
                and self.allowed(SEND)
                and self.messages.backends["whatsapp"].enabled()
            ):
                return False
        elif not calls:
            return False
        if name in ("telephony_blind_transfer", "telephony_send_dtmf") and not self._enabled(
            "sip"
        ):
            return False
        disabled = tool_catalog.disabled_tools(
            {tool_catalog.SETTING: load_setting(tool_catalog.SETTING)}
        )
        return (
            self.engine._clients.phone is self
            and not self.engine.in_call
            and self.engine._room_id == self.room
            and name in self.tools
            and name not in disabled
        )

    async def choose(
        self,
        action: Literal["dial", "transfer", "lookup", "send"],
        query: str,
        goal: str = "",
        fixed: Contact | None = None,
        *,
        message: str = "",
        message_routes: dict[str, MessageBackend] | None = None,
    ) -> PhoneChoice | None:
        """One owner dialog per session. The chosen route belongs to this action only."""
        if self._approval or self._closed:
            return None
        titles = {"sip": "SIP", "whatsapp": "WhatsApp"}
        routes: tuple[str, ...]
        if action == "send":
            if not message_routes or not message or not self.allowed(SEND):
                return None
            routes = tuple(message_routes)
            labels = [backend.account for backend in message_routes.values()]
            titles = {key: backend.title for key, backend in message_routes.items()}
        elif action == "lookup":
            if not self.allowed(LOOKUP):
                return None
            routes = ("whatsapp",)
            labels = [self._whatsapp_label]
        else:
            requested = "sip" if action == "transfer" else self._requested_service.get()
            routes = tuple(
                key
                for key in self.lines
                if (not requested or key == requested) and self._enabled(key)
            )
            if not routes:
                return None
            labels = [
                f"SIP · {self.lines[key].authority}" if key == "sip" else self.lines[key].authority
                for key in routes
            ]
        sources = [self.contacts]
        if "whatsapp" in routes and self.lookup and self.allowed(LOOKUP):
            sources.append(self.lookup.source)
        request = PhoneRequest(
            message=message,
            route_titles=titles,
            action=action,
            service="\n".join(labels),
            query=query,
            goal=goal,
            profiles=self.profiles if action == "dial" else (),
            sources=tuple(sources) if fixed is None else (),
            routes=routes,
            fixed=fixed,
        )
        self._approval = asyncio.create_task(confirm(request))
        try:
            choice = await self._approval
            if not choice:
                return None
            service = choice.service or (routes[0] if len(routes) == 1 else None)
            if not service or service not in routes:
                return None
            if action in ("dial", "transfer") and not self._enabled(service):
                return None
            if not choice.contact.valid(extensions=action != "send" and service == "sip"):
                return None
            if fixed is not None and choice.contact != fixed:
                return None
            if choice.contact.source and not choice.contact.source.available():
                return None
            return replace(choice, service=service)
        finally:
            self._approval = None

    def resolve_reference(self, actor: str, query: str) -> Contact | None:
        """Resolve a private selection only for the channel that made it."""
        if not re.fullmatch(r"wa-[0-9a-f]{32}", query):
            return None
        if self.lookup and self.allowed(LOOKUP):
            selected = self.lookup.selected(actor, query)
            if selected:
                return selected
        raise ValueError("Unknown contact reference")

    async def authorize(
        self, scope: Any, action: str, contact: str | None, phone_number: str | None, goal: str
    ) -> str:
        from roomkit_tools import AccessRefusedError

        name = "telephony_call" if action == "dial" else "telephony_blind_transfer"
        if not self.allowed(name) or scope.room_id != self.room:
            raise AccessRefusedError("Phone access has ended")
        fixed = None
        if phone_number is not None:
            fixed = Contact("", phone_number)
            if contact is not None or not fixed.valid(extensions=False):
                raise AccessRefusedError("Invalid phone destination")
        elif not contact or not contact.strip():
            raise AccessRefusedError("Missing phone destination")
        else:
            try:
                fixed = self.resolve_reference(scope.caller_id, contact)
            except ValueError as exc:
                raise AccessRefusedError("Unknown contact reference") from exc
        choice = await self.choose(
            "dial" if action == "dial" else "transfer", contact or "", goal, fixed
        )
        if not choice or not choice.service or not self.allowed(name):
            raise AccessRefusedError("Phone action declined. Do not retry automatically.")
        if action == "dial":
            # RoomKit reserves the only active call before invoking authorize.
            self.transport = choice.service
            self.cards.approve(scope, choice.contact.name, choice.service)
            self.profile = choice.profile or self.default_profile
            self.endings[scope] = {
                "goal": goal,
                "profile": self.profile.name or "Conversation",
                "service": choice.service,
            }
        destination = choice.contact.number
        if choice.service == "whatsapp":
            return destination
        return f"sip:{destination}@{self.lines['sip'].authority}"

    def _voice_settings(self) -> dict:
        # A text turn replaces conversation_mode and may override the LLM.
        # Take the saved voice settings independently for each call.
        settings = dict(self.engine._session_settings)
        # A desktop voice override must not replace the outgoing agent's own default.
        if "_desktop_voice_defaults" in settings:
            from roomkit_assistant.agent_profiles import VOICE_KEYS

            for key in ("conversation_mode", "provider", *VOICE_KEYS[settings["provider"]]):
                settings.pop(key, None)
            settings.update(settings.pop("_desktop_voice_defaults"))
        if self.engine.is_text:
            settings["conversation_mode"] = load_setting("conversation_mode")
        return self.profile.apply(settings)

    @property
    def instructions(self) -> str:
        return self.profile.instructions.strip()

    @asynccontextmanager
    async def voice_agent(
        self, scope: Any, call_id: str, goal: str, line: Any
    ) -> AsyncIterator[Any]:
        from roomkit_assistant.phone_voice import voice_agent

        try:
            async with voice_agent(
                self, scope, call_id, goal, line, self._voice_settings()
            ) as run:
                yield run
        except Exception as exc:
            logger.warning(
                "Phone session error service=%s types=%s", self.transport, _exception_types(exc)
            )
            raise
        finally:
            if self.transport == "whatsapp" and scope in self.endings:
                for key in ("failure_reason", "hangup_status"):
                    value = getattr(line, key, None)
                    if isinstance(value, str):
                        self.endings[scope][key] = value

    async def call(self, name: str, arguments: dict) -> str:
        from roomkit.core.exceptions import ToolRefusedError
        from roomkit.tools.context import current_tool_room_id

        if not self.allowed(name) or current_tool_room_id() != self.room:
            raise ToolRefusedError("Phone access is unavailable")
        if name in ("telephony_send_dtmf", "telephony_blind_transfer") and self.transport != "sip":
            raise ToolRefusedError("This control requires an active SIP call")
        if name == "telephony_call":
            # Service is an Assistant option. Keep the native roomkit-tools
            # contract intact, including its validation and trusted caller scope.
            arguments = dict(arguments)
            service = arguments.pop("service", None)
            if service is not None and (
                not isinstance(service, str) or not self._enabled(service)
            ):
                raise ToolRefusedError(
                    "Requested phone service unavailable. Do not switch services."
                )
            token = self._requested_service.set(service)
            try:
                result = str(await self.tools[name].handler(name, arguments))
            finally:
                self._requested_service.reset(token)
        else:
            result = str(await self.tools[name].handler(name, arguments))
        if name == "telephony_hangup" and json.loads(result).get("status") == "ending":
            self.cards.ending(arguments["call_id"])
        if name == "telephony_get_call_status":
            # Use the richer report only after the adapter has verified ownership.
            call_id = arguments["call_id"]
            if call_id in self._results:
                return self._results[call_id]
            if call_id in self._call_services:
                return json.dumps({**json.loads(result), "service": self._call_services[call_id]})
        if name == "telephony_call":
            receipt = json.loads(result)
            if receipt.get("status") == "accepted" and self.transport:
                self.cards.accepted(receipt["call_id"])
                self._call_services[receipt["call_id"]] = self.transport
                receipt.update(
                    service=self.transport,
                    owner_approved=True,
                    outcome_pending=True,
                    message="Already approved. Attempting the call. Wait for call_ended "
                    "before reporting a connection or result. Do not redial.",
                )
                return json.dumps(receipt)
        return result

    def track_call(self, call_id: str, row_id: str) -> None:
        """Keep the activity pending while roomkit-tools runs the approved call."""
        self._call_rows[call_id] = row_id
        if call_id in self._results:
            self._finish_row(json.loads(self._results[call_id]))

    def _finish_row(self, info: dict) -> None:
        row = self._call_rows.pop(info["call_id"], None)
        if row is None:
            return
        # The saved tool row doesn't need the mission or the recipient's words.
        fields = ("service", "status", "connected", "failure_reason", "hangup_status")
        summary = {k: info[k] for k in fields if k in info}
        status = info["status"]
        self.engine._show_tool_result(
            ToolResult(
                row,
                "completed"
                if status == "completed"
                else "cancelled"
                if status == "cancelled"
                else "failed",
                json.dumps(summary),
            )
        )

    async def report(self, scope: Any, info: dict) -> None:
        from roomkit import HookExecution, HookTrigger, WaitForIdle
        from roomkit.models import EventType, TextContent

        details = self.endings.pop(scope, {})
        service = details.get("service")
        info = {**info, "service": service, "owner_approved": True, "outcome_pending": False}
        if service == "whatsapp":
            # talk() records true only after the provider confirms media.
            details.setdefault("connected", False)
            for key in ("failure_reason", "hangup_status"):
                if key in details:
                    info[key] = details[key]
            # Older providers can return a local send result or no result at all.
            if details["connected"] and details.get("ended_by") in (
                "agent",
                "duration_limit",
                "phone_agent_disconnected",
            ):
                info.setdefault("hangup_status", "unknown")
            hangup = info.get("hangup_status")
            if hangup not in (None, "acknowledged", "already_ended") and (
                hangup != "sent" or details["connected"]
            ):
                warning = {
                    "sent": "WhatsApp hangup was sent without a delivery confirmation.",
                    "unknown": "The WhatsApp hangup could not be confirmed.",
                    "ack_timeout": "No WhatsApp hangup acknowledgment arrived in time.",
                    "ack_error": "WhatsApp returned an error for the hangup.",
                }.get(hangup, "WhatsApp closed locally.")
                info["hangup_warning"] = f"{warning} The other phone may still be connected."
        info = call_report(info, details)
        engine = self.engine
        session = engine._session_kit
        if engine._clients.phone is not self or not session or engine._room_id != scope.room_id:
            return
        payload = json.dumps(info, ensure_ascii=False)
        self._results[info["call_id"]] = payload
        self.cards.finished(scope, info)
        self._finish_row(info)
        if service == "whatsapp":
            logger.info(
                "WhatsApp call ended status=%s connected=%s", info["status"], info["connected"]
            )
            if "hangup_warning" in info:
                engine.session_notice.emit(info["hangup_warning"])
            elif info["status"] == "failed":
                engine.session_notice.emit(
                    "WhatsApp call failed after connecting."
                    if info["connected"]
                    else "WhatsApp call failed before an audio connection was established."
                )
        if engine.is_text and not self._hooked:

            @session.hook(HookTrigger.AFTER_BROADCAST, HookExecution.ASYNC)
            async def _phone_followup(event: Any, context: Any) -> None:
                if (
                    engine._clients.phone is not self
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
                    if key in self._reports and engine._clients.phone is self:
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
        if outcome.status not in ("sent", "queued", "unknown") and engine._clients.phone is self:
            self._reports.discard(info["call_id"])
            engine.session_notice.emit("Phone result available in call status.")

    async def close(self) -> None:
        self._closed = True
        cleanup = SessionCleanup()
        if self.messages:
            with cleanup.step("messages"):
                await self.messages.close()
        if self.lookup:
            with cleanup.step("contact lookup"):
                self.lookup.close()
        if self._approval:
            with cleanup.step("phone approval"):
                self._approval.cancel()
                await asyncio.gather(self._approval, return_exceptions=True)
        if self.backend is not None:
            with cleanup.step("phone backend"):
                await self.backend.close()
        # A self-chat listener can keep this device alive across conversations.
        if clear := getattr(self.whatsapp, "clear_contacts", None):
            with cleanup.step("WhatsApp contacts"):
                clear()
        self.endings.clear()
        self._results.clear()
        self._call_rows.clear()
        self._call_services.clear()
        cleanup.finish()
