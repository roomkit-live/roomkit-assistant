"""Connect tool rows and interactive MCP Apps to one conversation surface."""

from __future__ import annotations

import json
import logging
import os
from typing import TYPE_CHECKING, Any

from roomkit_assistant.app_logging import activity, debug_enabled
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.tool_events import ToolCall, ToolResult

if TYPE_CHECKING:
    from roomkit_assistant.engine import Engine
    from roomkit_assistant.widgets.chat_view import ChatView
    from roomkit_assistant.widgets.conversation_history import ConversationHistory
    from roomkit_assistant.widgets.mcp_app_widget import MCPAppWidget

logger = logging.getLogger(__name__)


class ToolActivityController:
    """Bind widgets by invocation id so concurrent tools cannot share a result."""

    def __init__(self, engine: Engine, chat: ChatView, history: ConversationHistory) -> None:
        self._engine = engine
        self._chat = chat
        self._history = history
        self.widgets: dict[str, MCPAppWidget] = {}
        engine.tool_started.connect(self.started)
        engine.tool_finished.connect(self.finished)

    def clear(self) -> None:
        self.widgets.clear()

    def started(self, call: ToolCall) -> None:
        if self._engine.state not in (EngineState.ACTIVE, EngineState.CONNECTING):
            return
        activity.info("Calling tool %s", call.name)
        self._chat.add_tool_call(call)
        self._history.changed()
        if call.resource_uri:
            self._engine.create_session_task(
                self.load_app(call),
                name=f"mcp_app_resource_{call.id}",
            )

    async def load_app(self, call: ToolCall) -> None:
        """Fetch HTML from MCP server and embed an app widget in the chat."""
        html: str | None = None
        mcp = self._engine.app_resources
        if mcp is None:
            return
        try:
            html = await mcp.read_resource(call.name, call.resource_uri)
        except Exception:
            logger.warning("Could not load interactive output for %s", call.name, exc_info=True)
            return  # Keep the ordinary tool row and its result available.
        if self._engine.app_resources is not mcp:
            return  # the chat it belonged to is gone
        row = self._chat.tool_call(call.id)
        if row is None:
            return
        if html and debug_enabled():
            # Cache for offline debugging
            import tempfile

            safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in call.name)
            path = os.path.join(tempfile.gettempdir(), f"mcp_app_{safe_name}.html")
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(html)
                logger.debug("MCP App HTML cached: %s (%d bytes)", path, len(html))
            except Exception:
                logger.debug("MCP App HTML cache write failed: %s", path, exc_info=True)

        widget = self._chat.attach_app(call.id, html)
        # HTML may arrive after the reply (and its autosave) completed.
        self._history.changed()
        if widget is None:
            return

        self.widgets[call.id] = widget

        # Push tool input to the app
        try:
            arguments = json.loads(call.arguments_json)
        except (json.JSONDecodeError, TypeError):
            logger.debug("Malformed tool arguments for %s, sending empty input", call.name)
            arguments = {}
        widget.send_tool_input(arguments)

        # Connect app-initiated tool calls
        widget.tool_call_requested.connect(
            lambda rid, tname, targs: self._handle_app_tool_request(
                rid,
                tname,
                targs,
                call.id,
                call.server_name,
            )
        )

        # Check if a result arrived before the widget was ready
        if row.result is not None:
            widget.send_tool_result(row.result.text)

    def _handle_app_tool_request(
        self,
        request_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        widget_key: str,
        origin_server: str,
    ) -> None:
        """Proxy a tools/call from an MCP App through the engine."""
        self._engine.create_session_task(
            self.proxy_call(request_id, tool_name, arguments, widget_key, origin_server),
            name=f"mcp_app_call_{request_id}",
        )

    async def proxy_call(
        self,
        request_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        widget_key: str,
        origin_server: str,
    ) -> None:
        mcp = self._engine.app_resources
        widget = self.widgets.get(widget_key)
        row = self._chat.tool_call(widget_key)
        if mcp is None or widget is None or row is None:
            return  # A queued request must not run in a replacement session.
        result = await self._engine.handle_app_tool_call(origin_server, tool_name, arguments)
        if (
            self._engine.app_resources is not mcp
            or self.widgets.get(widget_key) is not widget
            or self._chat.tool_call(widget_key) is not row
        ):
            return  # Navigation may have replaced this view while its call ran.
        if row.app_results.record(tool_name, arguments, result):
            self._history.changed()
        widget.send_tool_call_response(request_id, result)

    def finished(self, result: ToolResult) -> None:
        row = self._chat.tool_call(result.call_id)
        if row is None or row.result is not None:
            return  # A late result belongs to a cleared session, or is a duplicate.
        if result.status == "failed":
            activity.warning("Tool %s failed", row.call.name)
        elif result.status == "cancelled":
            activity.info("Tool %s cancelled", row.call.name)
        self._chat.finish_tool_call(result)
        self._history.changed()
        widget = self.widgets.get(result.call_id)
        if widget is not None:
            widget.send_tool_result(result.text)
