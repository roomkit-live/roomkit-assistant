"""Delegate a written task from the current personal Voice Channel turn."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from roomkit_assistant.conversation_tasks import READ_ONLY_FILE_TOOLS
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.memory import memory_active
from roomkit_assistant.providers import tools_enabled
from roomkit_assistant.settings import load_setting
from roomkit_assistant.tool_catalog import disabled_tools

if TYPE_CHECKING:
    from roomkit_assistant.conversations import ConversationStore
    from roomkit_assistant.engine import Engine

VOICE_TASK_TOOL = {
    "name": "start_conversation_task",
    "description": (
        "Start a written task for the user in this saved conversation. It keeps running "
        "after Live ends while the app is open. Use for background analysis, writing, "
        "document summaries or web research. The result appears here and in Activity. "
        "No desktop, file changes, project agents, CLI or MCP tools."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "task": {
                "type": "string",
                "description": "What to do and deliver, in the user's language.",
            },
            "source": {
                "type": "string",
                "enum": ["conversation", "files", "web"],
                "description": (
                    "Use conversation by default. Choose files for read-only access to "
                    "allowed folders or web for public research only when requested."
                ),
            },
        },
        "required": ["task"],
    },
}


class VoiceTaskTool:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self.store_for_room: Callable[[str], ConversationStore | None] | None = None

    def available(self, settings: dict) -> bool:
        """Only a personal Voice Channel session can delegate saved work."""
        engine = self._engine
        return bool(
            self.store_for_room
            and settings.get("vc_background")
            and settings.get("conversation_mode") == "voice_channel"
            and not engine.is_text
            and not engine.in_call
            and not engine._event_started
            and tools_enabled(settings, settings.get("vc_llm_provider", ""))
            and memory_active(settings)
            and VOICE_TASK_TOOL["name"] not in disabled_tools(settings)
        )

    def call(self, arguments: dict[str, Any]) -> str:
        """Accept work in the calling room before handing control back to Live."""
        from roomkit.tools.context import current_tool_room_id

        engine = self._engine
        room = current_tool_room_id()
        if (
            not room
            or room != engine._room_id
            or engine.state != EngineState.ACTIVE
            or engine._clients.vc_agent is None
            or not engine._clients.vc_agent.background
            or engine._kit_store is None
            or not self.available(engine._session_settings)
            or self.store_for_room is None
            or not load_setting("conversation_memory")
        ):
            return '{"error": "Saved tasks are unavailable in this session."}'
        task = arguments.get("task")
        source = arguments.get("source", "conversation")
        if not isinstance(task, str) or not task.strip():
            return '{"error": "Describe the task first."}'
        if source not in ("conversation", "files", "web"):
            return '{"error": "Choose conversation, files or web."}'
        if source == "files" and (
            not engine._services.files
            or not any(engine._services.files.serves(t) for t in READ_ONLY_FILE_TOOLS)
        ):
            return '{"error": "Read-only file tools are unavailable."}'
        if source == "web" and not engine._services.web:
            return '{"error": "Web tools are unavailable."}'
        store = self.store_for_room(room)
        if store is None:
            return '{"error": "The current conversation cannot be saved."}'
        # Follow the actual Voice Channel model choice, including its fallback.
        role = "background" if engine._clients.vc_agent.worker is not None else "conversation"
        try:
            task_id = engine.conversation_tasks.start_voice(
                store, room, task, source=source, role=role, settings=engine._session_settings
            )
        except ValueError as exc:
            return json.dumps({"error": str(exc)})
        return json.dumps(
            {
                "task_id": task_id,
                "status": "started",
                "message": (
                    "Confirm once. The result will appear here and in Activity, "
                    "even after Live ends."
                ),
            }
        )
