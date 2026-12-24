"""Tool dispatch mixin for the voice engine.

Owns the unified 0.7.x ``ToolHandler`` (``async (name, arguments) -> str``)
plus the companion attitude/desktop/MCP-App call paths.  Pulled out of
``engine.py`` because these are orthogonal to session lifecycle.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from roomkit_assistant import desktop_context, desktop_profiles, network_tools, phone_tools
from roomkit_assistant.account_config import RESERVED
from roomkit_assistant.acp_projects import acp_projects
from roomkit_assistant.agenda_tools import SETTINGS as AGENDA_SETTINGS
from roomkit_assistant.agenda_tools import AgendaService
from roomkit_assistant.agent_profiles import CONVERSATION
from roomkit_assistant.builtin_tools import handle_builtin_tool
from roomkit_assistant.cards.capture.model import Capture
from roomkit_assistant.cards.gallery.model import Gallery
from roomkit_assistant.cards.music.model import MusicCard
from roomkit_assistant.cards.schema import Snapshot
from roomkit_assistant.cards.search.model import Search
from roomkit_assistant.cards.timer import tools as timer_tools
from roomkit_assistant.cards.tools import (
    CardCommand,
    parse_card,
    skipped_card,
    without_card,
)
from roomkit_assistant.checklist_tools import ChecklistTools
from roomkit_assistant.cleanup import cleanup_stale_fds
from roomkit_assistant.clock_tools import NAMES as CLOCK_NAMES
from roomkit_assistant.clock_tools import ClockTools
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.home_control import CONTROL as HOME_CONTROL
from roomkit_assistant.home_tools import HomeService
from roomkit_assistant.recipe_tools import CardRecipeBackend, RecipeTools
from roomkit_assistant.session_clients import SessionClients
from roomkit_assistant.session_prompt import base_prompt
from roomkit_assistant.session_prompt import compose_attitude_prompt as compose_attitude_prompt
from roomkit_assistant.session_tools import SessionTools
from roomkit_assistant.task_progress import TaskProgress
from roomkit_assistant.task_steering import steer_task
from roomkit_assistant.tool_catalog import APP_TOOL_NAMES, VIEW_TOOLS
from roomkit_assistant.tool_events import ToolResult
from roomkit_assistant.tool_history import failure_row, finish_row, start_row
from roomkit_assistant.toolset import SESSION_TOOLS, ToolSet

if TYPE_CHECKING:
    from datetime import datetime

    from roomkit_assistant.acp_agents import ACPAgents
    from roomkit_assistant.cards.home.reading import HomeTap
    from roomkit_assistant.cards.phone.model import PhoneCard
    from roomkit_assistant.cards.search.results import SearchResults
    from roomkit_assistant.cards.timer.service import TimerService
    from roomkit_assistant.follow_ups.service import FollowUps
    from roomkit_assistant.mcp_manager import MCPManager
    from roomkit_assistant.notifications import NotificationHistory
    from roomkit_assistant.skill_tasks.service import SkillTasks
    from roomkit_assistant.voice_tasks import VoiceTaskTool

logger = logging.getLogger(__name__)

# What a tool answers: text, or text and images (roomkit's ToolResult).
ToolOutput = str | list[Any]


class ToolMixin:
    """Tool / attitude / desktop handlers for ``Engine``.

    Clients and built-in services belong to the current conversation.
    """

    # Type declarations (attributes are assigned on the concrete Engine)
    _clients: SessionClients
    _toolset: ToolSet | None
    _attitude: str
    _attitude_name: str
    _base_system_prompt: str
    _room_id: str
    _session_since: datetime
    _resume_context: str
    _memory_recap: str
    _session_settings: dict
    _desktop_context: desktop_context.DesktopContext | None
    _kit: Any
    _acp: ACPAgents | None
    _task_progress: TaskProgress
    voice_task_tool: VoiceTaskTool
    timers: TimerService
    _failed_card: str | None
    _search_results: SearchResults | None
    present_view: Callable[[dict], None] | None = None
    card_control: Callable[[CardCommand], dict] | None = None
    _event_started: bool
    _text_ready: bool
    _services: SessionTools
    follow_ups: FollowUps | None = None
    skill_tasks: SkillTasks | None = None
    notifications: NotificationHistory | None = None
    load_checklist: Callable[[str], dict | None] | None = None
    save_checklist: Callable[[str, dict], None] | None = None
    _ai_channel: Any
    _channel: Any
    _session: Any

    def _progress_available(self, settings: dict) -> bool:
        return not self.in_call and bool(
            settings.get("conversation_memory")
            or settings.get("vc_background")
            or acp_projects(settings)
            or self._task_progress.has_tasks(self._room_id)
        )

    def _compose_session_prompt(self, settings: dict, *, voice_note: str = "") -> str:
        """The session's system prompt: the user's, plus the attitude section.

        The user's base prompt is kept apart so set_attitude can rebuild the
        full prompt mid-session (AIChannel.set_system_prompt in the voice
        channel, reconfigure_session in realtime) without stripping the old
        attitude out of it. The voice note holds session context such as
        TTS capabilities or the local time when a Live session opened.
        """
        from roomkit_assistant.engine_audio import resolve_attitude

        names = {tool["name"] for tool in self._toolset.builtin} if self._toolset else set()
        if not self.voice_task_tool.available(settings):
            names.discard("start_conversation_task")
        self._base_system_prompt = base_prompt(
            settings,
            names,
            voice_note=voice_note,
            voice=not self.is_text,
            live_views=self._services.views is not None and self._services.views.gemini_live,
            personal=not self.in_call
            and not self._event_started
            and not settings.get("join_call"),
        )
        self._memory_recap = self._resume_context
        attitude = self._attitude or resolve_attitude(settings)
        if attitude:
            self._attitude = attitude
            if not self._attitude_name:
                self._attitude_name = settings.get("selected_attitude", "") or attitude
        return self._session_prompt()

    def _session_prompt(self) -> str:
        """The user's prompt, the memory recap, then the attitude section."""
        base = self._base_system_prompt
        if self._memory_recap:
            base = f"{base}\n\n{self._memory_recap}"
        return compose_attitude_prompt(base, self._attitude)

    async def _handle_tool_call(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> ToolOutput:
        """Handle built-in tools or forward to MCP manager.

        Unified 0.7.x ToolHandler signature: ``async (name, arguments) -> str``
        — shared by AIChannel and RealtimeVoiceChannel. Use
        ``roomkit.get_current_voice_session()`` if a session handle is ever
        needed here.
        """
        from roomkit.tools import current_tool_call

        app_info = (
            self._clients.mcp.get_app_tool_info(name)
            if self._clients.mcp and self._uses_mcp(name)
            else None
        )
        origin = current_tool_call()
        intent = (
            self._tool_intents.pop(origin.tool_call_id, "")  # type: ignore[attr-defined]
            if origin is not None and origin.tool_call_id
            else ""
        )
        if name == "show_card":
            kind = arguments.get("type")
            if (
                self._failed_card is not None
                and kind == self._failed_card
                and self._cards_allowed()
            ):
                # A hosted backend can keep sending variants of a rejected card
                # in one answer. Only report the first failure in Chat. Let a
                # corrected payload through immediately, even in the same turn.
                try:
                    parse_card(arguments)
                except ValueError:
                    return skipped_card()
        clients = self._clients
        call = start_row(name, arguments, intent, app_info)
        try:
            self.tool_started.emit(call)  # type: ignore[attr-defined]
        except RuntimeError:
            pass  # Qt may already have destroyed the engine during teardown.

        try:
            output = await self._dispatch_tool_call(name, arguments)
        except asyncio.CancelledError:
            self._show_tool_result(
                ToolResult(call.id, "cancelled", '{"error": "Tool call stopped."}')
            )
            raise
        except Exception as failure:
            self._show_tool_result(failure_row(call, failure))
            raise

        if self._clients is not clients:
            # A late completion must never attach to a replacement phone or media card.
            self._show_tool_result(ToolResult(call.id, "cancelled", '{"error":"Session ended."}'))
            return output
        result, pending = finish_row(call, output)
        if pending is not None and self._clients.phone is not None:
            self._clients.phone.track_call(pending, call.id)
            return output
        if name == "media_control" and result.status == "completed" and self._cards_allowed():
            self._safe_emit(self.media_key_sent, arguments["action"])  # type: ignore[attr-defined]
        elif (
            name == "play"
            and result.status == "completed"
            and self._toolset is not None
            and self._toolset.has_device_playback
            and self._cards_allowed()
        ):
            # The MCP server confirms the command, not the current track or playback state.
            player = MusicCard(source=self._toolset.servers[name])
            self._safe_emit(self.card_requested, player)  # type: ignore[attr-defined]
        self._show_tool_result(result)
        return output

    def _show_tool_result(self, result: ToolResult) -> None:
        try:
            self.tool_finished.emit(result)  # type: ignore[attr-defined]
        except RuntimeError:
            pass

    def _uses_mcp(self, name: str) -> bool:
        if self._toolset is not None:
            return self._toolset.offers_mcp(name)
        return name not in APP_TOOL_NAMES and not (
            self._clients.cli and self._clients.cli.has_tool(name)
        )

    async def _permitted(self, name: str, arguments: dict) -> bool:
        from roomkit.tools.context import current_tool_room_id

        tools = self._toolset
        if not tools or not tools.access:
            return bool(
                self._session_settings.get(desktop_profiles.SETTING, CONVERSATION) == CONVERSATION
            )
        room = current_tool_room_id()
        task = bool(room and room != self._room_id)
        if task and name in SESSION_TOOLS:
            return False
        allowed = await tools.access.authorize(
            name,
            arguments,
            self.workspace_approval_requested.emit,  # type: ignore[attr-defined]
            autonomous=task or self._event_started,
        )
        return allowed and self._toolset is tools

    async def _dispatch_tool_call(self, name: str, arguments: dict[str, Any]) -> ToolOutput:
        """Keep dispatch and provider failure semantics separate from UI events."""

        if name in self._disabled_tools:  # type: ignore[attr-defined]
            # Turned off in Tools & Skills → Built-in tools: never declared, never run.
            return '{"error": "Unknown tool"}'
        # A model may still request a tool missing from this channel's declarations.
        if self._session_settings.get(desktop_profiles.SETTING, CONVERSATION) != CONVERSATION and (
            self._toolset is None or not any(t["name"] == name for t in self._toolset.all)
        ):
            return '{"error": "Unknown tool"}'
        if not await self._permitted(name, arguments):
            return '{"error": "Tool use denied by profile"}'
        engine_result = await self._handle_engine_tool(name, arguments)
        if engine_result is not None:
            return engine_result

        builtin_result = handle_builtin_tool(name)
        if builtin_result is not None:
            return builtin_result

        if self._clients.cli is not None and self._clients.cli.has_tool(name):
            return await self._clients.cli.handle_tool_call(name, arguments)

        if self._clients.mcp is None or not self._uses_mcp(name):
            # roomkit reads this envelope as "not served here", not a result.
            return '{"error": "Unknown tool"}'

        return await self._call_mcp_tool(self._clients.mcp, name, arguments)

    def _setup_clocks(self, builtin: list[dict], off: frozenset[str]) -> None:
        self._services.clocks = ClockTools.create()
        if self._services.clocks is not None:
            self._services.clocks.install(
                builtin, off, cards=not self.in_call and "show_card" not in off
            )

    def _setup_home(self, settings: dict, builtin: list[dict], off: frozenset[str]) -> None:
        self._services.home = None
        if self.in_call or self._event_started or settings.get("join_call"):
            return

        def active() -> bool:
            return (
                self._services.home is service
                and not self._event_started
                and self._private_session_tool(HOME_CONTROL)
            )

        service = HomeService.create(settings, active)
        self._services.home = service
        if service is not None:
            builtin.extend(service.definitions(cards="show_card" not in off))
            self._reserve_card(builtin, "home")

    def _owns_call_card(self, card: PhoneCard) -> bool:
        phone = self._clients.phone
        return phone is not None and phone.cards.current is card and phone.room == self._room_id

    def publish_call_card(self, card: PhoneCard) -> None:
        # Report transitions from the current line even while the view is hidden.
        # The controller checks visibility again when the signal arrives.
        if self._owns_call_card(card):
            self._safe_emit(self.card_requested, card)

    def can_show_call(self, card: PhoneCard) -> bool:
        return (
            self._owns_call_card(card)
            and self._state in (EngineState.ACTIVE, EngineState.READY)
            and not self.in_call
            and not ({"show_card", "telephony_call"} & self._disabled_tools)
        )

    def hang_up_card(self, card: PhoneCard) -> None:
        if self._clients.phone is not None and self.can_show_call(card):
            self.create_session_task(
                self._clients.phone.cards.hang_up(card), name="phone_card_hangup"
            )

    def control_home(self, tap: HomeTap) -> None:
        service = self._services.home

        async def run() -> None:
            observed = None
            try:
                if (
                    service is not None
                    and service is self._services.home
                    and self._cards_allowed()
                    and self._private_session_tool(HOME_CONTROL)
                ):
                    _, card = await service.call(HOME_CONTROL, tap.arguments(), tap=tap)
                    if self._services.home is service and self._cards_allowed():
                        observed = card
            finally:
                self._safe_emit(self.home_tap_finished, tap, observed)  # type: ignore[attr-defined]

        self.create_session_task(run(), name="home_control_tap")  # type: ignore[attr-defined]

    def _setup_agenda(self, settings: dict, builtin: list[dict], off: frozenset[str]) -> None:
        self._services.agenda = {}
        if self.in_call or self._event_started:
            return
        for name in AGENDA_SETTINGS:
            if name not in off and (service := AgendaService.create(name, settings)):
                self._services.agenda[name] = service
                builtin.append(service.definition(cards="show_card" not in off))

    def _setup_checklist(self, builtin: list[dict], off: frozenset[str]) -> None:
        self._services.checklist = None
        if self.in_call:
            return
        room = self._room_id
        if "manage_checklist" not in off:

            def active() -> bool:
                return (
                    self._services.checklist is service
                    and self._room_id == room
                    and self._private_session_tool("manage_checklist")
                )

            def save(snapshot: dict) -> None:
                if self.save_checklist is not None:
                    self.save_checklist(room, snapshot)

            def display(card: Snapshot | None) -> dict:
                if not active() or not self._cards_allowed():
                    return {"display": "disabled", "visible": False}
                if card is not None:
                    self._safe_emit(self.card_requested, card)  # type: ignore[attr-defined]
                if self.card_control is not None:
                    try:
                        state = self.card_control(
                            CardCommand("checklist", "reopen" if card else "show")
                        )
                        return {
                            k: v
                            for k, v in state.items()
                            if k not in ("item_count", "checked_count")
                        }
                    except ValueError:
                        pass
                return {"display": "unavailable", "visible": False}

            initial = self.load_checklist(room) if self.load_checklist else None
            service = ChecklistTools.create(initial, active, save, display)
            if service is None:
                return
            self._services.checklist = service
            builtin.append(service.definition(cards="show_card" not in off))
        self._reserve_card(builtin, "checklist")

    @staticmethod
    def _reserve_card(builtin: list[dict], kind: str) -> None:
        for i, tool in enumerate(builtin):
            if tool["name"] == "show_card":
                builtin[i] = without_card(tool, kind)

    def _setup_recipe(self, builtin: list[dict], off: frozenset[str]) -> None:
        self._services.recipe = None
        if self.in_call:
            return
        if "manage_recipe" not in off and not self._event_started:
            room = self._room_id
            control = self.card_control
            cards = "show_card" not in off and control is not None

            def active() -> bool:
                return (
                    self._services.recipe is service
                    and self._room_id == room
                    and self._private_session_tool("manage_recipe")
                    and (not cards or (self.card_control is control and self._cards_allowed()))
                )

            def display(card: Snapshot) -> None:
                if active():
                    self._safe_emit(self.card_requested, card)  # type: ignore[attr-defined]

            backend = (
                CardRecipeBackend(control, display) if cards and control is not None else None
            )
            service = RecipeTools.create(active, backend)
            if service is None:
                return
            self._services.recipe = service
            builtin.append(service.definition())
        self._reserve_card(builtin, "recipe")

    def toggle_checklist(self, label: str) -> None:
        if self._services.checklist is not None and self._cards_allowed():
            self.create_session_task(  # type: ignore[attr-defined]
                self._services.checklist.toggle(label), name="checklist_tap"
            )

    def _cards_allowed(self) -> bool:
        return self._private_session_tool("show_card")

    def _private_session_tool(self, name: str) -> bool:
        from roomkit.tools.context import current_tool_room_id

        room = current_tool_room_id()
        return (
            self._state == EngineState.ACTIVE
            and not self.in_call
            and (not room or room == self._room_id)
            and name not in self._disabled_tools
        )

    async def _handle_engine_tool(self, name: str, arguments: dict[str, Any]) -> ToolOutput | None:
        """Route a session tool. None means another source may serve it."""
        if name == "show_card":
            return self._show_card(arguments)
        if name == desktop_context.TOOL_NAME:
            return self._desktop_snapshot()
        if name == "end_conversation":
            return await self._hang_up()
        if name == "set_attitude":
            return await self._apply_attitude_by_name(arguments.get("name", ""))
        if name == "name_speaker":
            from roomkit_assistant.speaker_naming import name_speaker_tool

            return name_speaker_tool(self, arguments)
        if name == "generate_image":
            return await self._generate_image(arguments)
        if name == "recall_conversations":
            return await self._recall_conversations(arguments)
        for handler in (self._call_session_service, self._call_device_tool, self._call_task_tool):
            result = await handler(name, arguments)
            if result is not None:
                return result
        return None

    async def _call_session_service(
        self, name: str, arguments: dict[str, Any]
    ) -> ToolOutput | None:
        services = self._services

        def allowed(tool: str) -> bool:
            return self._services is services and self._private_session_tool(tool)

        def display(card: Any) -> None:
            if allowed("show_card"):
                if name == "manage_automations":
                    services.task_review = card
                if name == "manage_watches":
                    services.watch_review = card
                self._safe_emit(self.card_requested, card)

        if name.startswith(RESERVED):
            if services.accounts is None or not allowed(name):
                return '{"error": "Unknown tool"}'
            result = await services.accounts.call(name, arguments)
            return result if allowed(name) else '{"error":"Private source access ended"}'

        if name in VIEW_TOOLS:
            views = services.views
            if views is None or self.present_view is None:
                return '{"error": "Unknown tool"}'
            return await views.call(
                name, arguments, lambda: allowed(name) and allowed("show_ui"), self.present_view
            )

        if name == "list_notifications":
            from roomkit_assistant.notification_tool import call as read_inbox

            if self.notifications is None or self._event_started or not allowed(name):
                return '{"error":"Notifications require a personal conversation"}'
            return read_inbox(
                self.notifications,
                arguments,
                self._disabled_tools,
                display if self._cards_allowed() else None,
                session=self._session_settings,
            )
        if name == "manage_automations":
            from roomkit_assistant.skill_tasks.tools import call as review_task

            if self.skill_tasks is None or self._event_started:
                return '{"error":"Scheduled skills require a personal conversation"}'
            if not allowed(name):
                from roomkit.tools.context import current_tool_room_id

                from roomkit_assistant.skill_tasks.tools import read_report

                # An idle chat can consume only its own requested check, once.
                key = arguments.get("automation_id")
                if (
                    self._state == EngineState.READY
                    and self._text_ready
                    and not self.in_call
                    and current_tool_room_id() == self._room_id
                    and arguments.get("action") == "history"
                    and isinstance(key, str)
                    and (started := services.search_reports.pop(key, None))
                ):
                    return read_report(
                        self.skill_tasks,
                        key,
                        started,
                        self._disabled_tools,
                        session=self._session_settings,
                    )
                return '{"error":"Scheduled skills require a personal conversation"}'
            return await review_task(
                self.skill_tasks,
                arguments,
                self._disabled_tools,
                display if self._cards_allowed() else None,
                session=self._session_settings,
            )
        if name == "manage_watches":
            from roomkit_assistant.follow_ups.tools import call

            if self.follow_ups is None or self._event_started or not allowed(name):
                return '{"error":"Follow-ups require a personal conversation"}'
            return await call(
                self.follow_ups,
                arguments,
                self._disabled_tools,
                display if self._cards_allowed() else None,
                session=self._session_settings,
            )

        private = await services.call_private(name, arguments, allowed, display)
        if private is not None:
            return private

        if name in CLOCK_NAMES and services.clocks is not None:
            clocks = services.clocks
            if not clocks.enabled(name, self._disabled_tools):
                return '{"error":"Unknown tool"}'

            return await clocks.call(name, arguments, display if self._cards_allowed() else None)

        if name in network_tools.NETWORK_TOOL_NAMES:
            return await self._call_network_tool(name, arguments)
        if services.files is not None and services.files.serves(name):
            return await services.files.call(name, arguments)
        if services.web is not None and services.web.serves(name):
            return await self._call_web_tool(name, arguments)
        return None

    async def _call_device_tool(self, name: str, arguments: dict[str, Any]) -> ToolOutput | None:
        from roomkit_assistant.desktop_tools import serves

        if name in timer_tools.NATIVE or name in timer_tools.ACTIONS:
            if not timer_tools.enabled(name, self._disabled_tools):
                return '{"error": "Unknown tool"}'
            return await self.timers.call(name, arguments)
        if serves(name):
            return await self._call_desktop_tool(name, arguments)
        if name in phone_tools.PHONE_TOOLS:
            if self._clients.phone is None:
                return '{"error": "Phone unavailable"}'
            return await self._clients.phone.call(name, arguments)
        return None

    def _desktop_snapshot(self) -> str:
        from roomkit import get_current_voice_session

        context = self._desktop_context
        if (
            context is None
            or not context.realtime
            or self._session is None
            or get_current_voice_session() is not self._session
        ):
            return '{"error": "Desktop context unavailable"}'
        return context.snapshot()

    def _show_card(self, arguments: dict[str, Any]) -> str:
        if not self._cards_allowed():
            return skipped_card("Assistant cards unavailable in this conversation")
        if arguments.get("type") == "home" and self._services.home is not None:
            return skipped_card("Use get_home_status when available for a fresh home reading")
        if arguments.get("type") == "recipe" and (
            self._services.recipe is not None
            or self._event_started
            or "manage_recipe" in self._disabled_tools
        ):
            return skipped_card("Recipes require the manage_recipe tool when enabled")
        if arguments.get("type") == "checklist" and (
            self._services.checklist is not None or "manage_checklist" in self._disabled_tools
        ):
            return skipped_card("Lists require the manage_checklist tool when enabled")
        try:
            card = parse_card(arguments)
            if isinstance(card, CardCommand):
                if self.card_control is None:
                    return skipped_card("Assistant display unavailable")
                result = self.card_control(card)
            else:
                if isinstance(card, Search):
                    # A final selection takes precedence over any pending lookups.
                    self._search_results = None
                self._safe_emit(self.card_requested, card)  # type: ignore[attr-defined]
                result = card.result()
                if isinstance(card, Snapshot) and self.card_control is not None:
                    result.update(self.card_control(CardCommand(card.kind, "show")))
        except ValueError as exc:
            kind = arguments.get("type")
            if isinstance(kind, str):
                self._failed_card = kind
            return skipped_card(exc)
        self._failed_card = None
        return json.dumps(result)

    async def _call_task_tool(self, name: str, arguments: dict[str, Any]) -> ToolOutput | None:
        if name == "steer_task":
            return await steer_task(self, arguments)
        if name == "start_conversation_task":
            return self.voice_task_tool.call(arguments)
        if name == "task_progress":
            from roomkit.tools.context import current_tool_room_id

            room = current_tool_room_id()
            if self.in_call or not room or room != self._room_id:
                return '{"error": "Task progress unavailable in this conversation"}'
            task_id = arguments.get("task_id", "")
            if not isinstance(task_id, str):
                return '{"error": "Expected a task ID"}'
            return json.dumps(self._task_progress.snapshot(room, task_id), ensure_ascii=False)
        if name == "coding_task_models":
            from roomkit.tools.context import current_tool_room_id

            room = current_tool_room_id()
            acp = self._acp
            return json.dumps(acp.models_in(room) if acp and room == self._room_id else [])
        return None

    async def _call_network_tool(self, name: str, arguments: dict[str, Any]) -> ToolOutput:
        from roomkit.tools.context import current_tool_call, current_tool_room_id

        adapter = self._services.network.get(name)
        if adapter is None:
            return '{"error": "Unknown tool"}'

        def allowed() -> bool:
            return (
                self._services.network.get(name) is adapter
                and not self.in_call
                and current_tool_room_id() == self._room_id
                and network_tools.still_enabled(name)
            )

        if not allowed():
            return '{"error": "Unknown tool"}'
        result: ToolOutput = await adapter.handler(name, arguments)
        # The adapter also supplies a structured inventory for host UIs. We only
        # need its model-facing text, never the extra device IDs on tool events.
        if call := current_tool_call():
            call.structured_content = None
        if not allowed():
            return '{"error": "Network access ended"}'
        return result

    async def _recall_conversations(self, arguments: dict[str, Any]) -> str:
        """Search every conversation in the history but this session's words
        (``memory.recall_conversations``), with the app's kit and its store.

        The history's titles are read off the loop, where a session's audio runs.
        """
        from roomkit import ToolFailedError

        from roomkit_assistant.conversations import ConversationStore
        from roomkit_assistant.memory import recall_conversations

        try:
            catalogue = await asyncio.to_thread(ConversationStore().list)
        except sqlite3.Error as exc:
            logger.exception("Could not read the conversation history")
            raise ToolFailedError("The conversation search failed.") from exc
        profile_id = self._session_settings.get(desktop_profiles.SETTING, CONVERSATION)
        catalogue = [item for item in catalogue if item.profile_id == profile_id]
        return await recall_conversations(
            getattr(self, "_kit", None),
            arguments,
            self._room_id,
            since=self._session_since,
            catalogue=catalogue,
        )

    async def _generate_image(self, arguments: dict[str, Any]) -> list[Any]:
        """Draw, show the image in the chat, and give the model what it drew:
        the text of it and a copy to look at (``drawing_result``).
        """
        from roomkit import ToolRefusedError

        from roomkit_assistant.image_generation import drawing_result

        studio = self._clients.images
        if studio is None:
            raise ToolRefusedError("Image generation is off in this session.")
        drawing = await studio.draw(
            str(arguments.get("prompt") or ""),
            size=str(arguments.get("size") or "") or None,
            edit=bool(arguments.get("edit")),
            image_id=str(arguments.get("image_id") or "") or None,
        )
        if self._clients.images is not studio:
            raise ToolRefusedError("The image session has ended.")
        self._add_image_cost(drawing.usage, studio.pricing())  # type: ignore[attr-defined]
        try:
            self.images_shown.emit(drawing.images)  # type: ignore[attr-defined]
            if drawing.images and self._cards_allowed():
                gallery = Gallery(tuple(drawing.images))
                self._safe_emit(self.card_requested, gallery)  # type: ignore[attr-defined]
        except RuntimeError:
            pass  # Qt may already have destroyed the engine during teardown.
        return drawing_result(drawing)

    async def _hang_up(self) -> str:
        """End the session once the goodbye is spoken (``session_ending``).

        roomkit waits for its end, a few seconds at most, and a second call
        changes nothing.
        """
        from roomkit import ToolRefusedError

        channel, session = self._channel, self._session  # type: ignore[attr-defined]
        if channel is None or session is None:
            raise ToolRefusedError("No voice session is open.")
        await channel.hang_up(session)
        return '{"status": "ok", "message": "The conversation is ending."}'

    async def _call_mcp_tool(
        self,
        mcp: MCPManager,
        name: str,
        arguments: dict[str, Any],
    ) -> str:
        """Run an MCP tool for the model; a failure raises ``ToolFailedError``."""
        try:
            return await mcp.handle_tool_call(name, arguments)
        finally:
            # MCP/anyio can leak orphaned timer callbacks under qasync when a
            # tool call fails or the server crashes.  Run a lightweight cleanup
            # after every MCP call to prevent 100% CPU spin loops.
            # timers_only=True: don't touch FD notifiers during an active session.
            cleanup_stale_fds(timers_only=True)

    async def _apply_attitude_by_name(self, name: str) -> str:
        """Look up an attitude by name and apply it.

        A missing or unknown name is refused (``ToolRefusedError``) with the
        names the model can pick from: Gemini reads any returned body as a
        success.
        """
        from roomkit import ToolRefusedError

        if not name:
            raise ToolRefusedError("Attitude name is required.")

        # Look up in presets
        from roomkit_assistant.constants import ATTITUDE_PRESETS

        for pname, ptext in ATTITUDE_PRESETS:
            if pname.lower() == name.lower():
                return await self._apply_attitude(pname, ptext)

        custom = self._custom_attitudes()
        for att in custom:
            if att.get("name", "").lower() == name.lower():
                return await self._apply_attitude(att["name"], att.get("text", ""))

        available = [n for n, _ in ATTITUDE_PRESETS]
        available += [att["name"] for att in custom if att.get("name")]
        raise ToolRefusedError(f"Unknown attitude '{name}'. Available: {', '.join(available)}.")

    def _custom_attitudes(self) -> list[dict]:
        """The user's custom attitudes, from the session's settings snapshot.

        Never ``load_settings()`` here: it reads every secret from the OS
        keyring, synchronously on the event loop (and may prompt the macOS
        Keychain) — mid-conversation, for one JSON list the session has.
        """
        try:
            attitudes = json.loads(self._session_settings.get("custom_attitudes", "[]"))
        except (json.JSONDecodeError, TypeError):
            return []
        if not isinstance(attitudes, list):
            return []
        return [att for att in attitudes if isinstance(att, dict)]

    async def _apply_attitude(self, name: str, description: str) -> str:
        """Apply a known attitude and update the live system prompt.

        Routing:

        * **Voice-channel mode** (``_ai_channel`` is set) — pushes the full
          prompt via the public ``AIChannel.set_system_prompt``.  ``AIChannel``
          builds context fresh every turn, so the new prompt takes effect on
          the next LLM turn.
        * **Realtime mode** (``_channel`` is a ``RealtimeVoiceChannel``) —
          calls the public ``reconfigure_session(session, system_prompt=…)``.
          That pushes a ``session.update`` to Gemini Live / OpenAI Realtime
          so the attitude changes mid-session without restarting.
        """
        self._attitude = description
        self._attitude_name = name

        new_prompt = self._session_prompt()

        if self._ai_channel is not None:
            # Voice-channel mode: AIChannel rebuilds context per turn, so this
            # takes effect on the next turn without dropping memory/tool state.
            self._ai_channel.set_system_prompt(new_prompt)
        elif self._channel is not None and hasattr(self._channel, "reconfigure_session"):
            # Realtime mode: push to the provider via the public API so the
            # agent switches tone mid-conversation without restarting.
            try:
                await self._channel.reconfigure_session(self._session, system_prompt=new_prompt)
            except Exception:
                logger.exception("reconfigure_session failed for attitude change")

        try:
            self.attitude_changed.emit(self._attitude_name)  # type: ignore[attr-defined]
        except Exception:
            pass
        return json.dumps(
            {
                "status": "ok",
                "attitude": name,
                "instruction": f"Adopt this attitude now: {description}",
            }
        )

    async def _call_desktop_tool(self, name: str, arguments: dict[str, Any]) -> ToolOutput:
        """Pass the original tool output to the model, even if previewing fails."""
        from roomkit_assistant.desktop_tools import call_desktop_tool

        clients = self._clients
        output = await call_desktop_tool(name, arguments)
        if clients is self._clients and (capture := Capture.from_result(name, arguments, output)):
            self.keep_photo(capture)
            if self._cards_allowed():
                self._safe_emit(self.card_requested, capture)  # type: ignore[attr-defined]
        return output

    def keep_photo(self, capture: Capture) -> None:
        """Keep photos available for edits. Screenshots stay out of Chat and the studio."""
        if not capture.photo:
            return
        if self._clients.images is not None:
            self._clients.images.last = capture.images[-1]
        self._safe_emit(self.images_shown, capture.images)  # type: ignore[attr-defined]

    async def _call_web_tool(self, name: str, arguments: dict[str, Any]) -> ToolOutput:
        web, results = self._services.web, self._search_results
        assert web is not None
        if (
            name != "web_search"
            or results is None
            or self._event_started
            or not self._cards_allowed()
        ):
            return await web.call(name, arguments)

        output, data = await web.search_with_sources(arguments)
        if (
            web is self._services.web
            and results is self._search_results
            and self._cards_allowed()
            and (card := results.add(data))
        ):
            self._safe_emit(self.card_requested, card)  # type: ignore[attr-defined]
        return output

    async def handle_app_tool_call(
        self,
        origin_server: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> str:
        """Proxy a tool call initiated by an MCP App back through MCP.

        MCP App UIs are trusted only for their owning MCP server.  They cannot
        call built-in tools or tools registered by other MCP servers.
        """
        if self._clients.mcp is None:
            return json.dumps({"error": "MCP not connected"})
        if self._session_settings.get(desktop_profiles.SETTING, CONVERSATION) != CONVERSATION and (
            not self._toolset
            or not self._toolset.offers_mcp(tool_name)
            or self._toolset.servers.get(tool_name) != origin_server
            or not await self._permitted(tool_name, arguments)
        ):
            return json.dumps({"error": "Tool use denied by profile"})
        try:
            try:
                return await self._clients.mcp.handle_app_tool_call(
                    origin_server, tool_name, arguments
                )
            finally:
                cleanup_stale_fds(timers_only=True)
        except Exception as exc:
            logger.exception("MCP App tool call %r failed", tool_name)
            return json.dumps({"error": str(exc)})
