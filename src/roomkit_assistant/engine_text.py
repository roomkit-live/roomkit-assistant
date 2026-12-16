"""Typed turns through roomkit's AIChannel, without audio devices or voice models.

The selected thread keeps its session on the app's kit across requests,
keeping MCP Apps connected. Earlier context seeds the session; roomkit
remembers subsequent turns in its room.
WebSocketChannel delivers through in-process callbacks, with no socket opened.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from typing import Any

from roomkit_assistant.clock_context import register_clock_context
from roomkit_assistant.conversation_tasks import app_task_room
from roomkit_assistant.engine_state import EngineState
from roomkit_assistant.engine_vc_helpers import (
    LOCAL_LLMS,
    local_window,
    reasoning_options,
    start_local_llm,
)
from roomkit_assistant.features import FeatureUnavailableError
from roomkit_assistant.hooks import register_tool_intents
from roomkit_assistant.image_messages import ImageSessionWindow, message_content
from roomkit_assistant.images import ImageAttachment
from roomkit_assistant.memory import within_window
from roomkit_assistant.missing_key import MissingKeyError
from roomkit_assistant.providers import (
    create_ai_provider,
    has_own_llm,
    llm_settings,
    tools_enabled,
)
from roomkit_assistant.providers.llamacpp import context_overflow
from roomkit_assistant.session_clients import SessionClients
from roomkit_assistant.session_usage import SessionUsage, _model_pricing
from roomkit_assistant.text_chat import text_chat_unavailable
from roomkit_assistant.toolset import ToolSet, tool_search_options

logger = logging.getLogger(__name__)


class TextMixin:
    _clients: SessionClients
    _kit: Any
    _ai_channel: Any
    _channel: Any
    _toolset: ToolSet | None
    _usage: SessionUsage
    _room_id: str
    _text_ready: bool
    _cancelling_text_response: bool
    _text_images: tuple[ImageAttachment, ...]
    _resume_image_entries: list[dict]
    _text_vision: bool

    async def _start_text(self, settings: dict, text: str) -> None:
        from roomkit import RoomKit
        from roomkit.channels import AIChannel
        from roomkit.models import ChannelCategory, HookExecution, HookTrigger, RetryPolicy

        from roomkit_assistant.memory import ensure_room
        from roomkit_assistant.text_channel import DesktopTextChannel

        try:
            if reason := text_chat_unavailable(settings):
                raise ValueError(reason)
            # Typed turns read their own model's settings (Text chat tab).
            own_model = has_own_llm(settings, "text")
            settings = llm_settings(settings, "text")
            provider_name = settings.get("vc_llm_provider", "anthropic")
            session, _store = await self._attach_session(RoomKit, settings)  # type: ignore[attr-defined]
            kit = session.kit
            provider = create_ai_provider(
                provider_name, settings, role="text" if own_model else "conversation"
            )
            self._clients.ai_provider = provider  # the engine closes it, not the channel
            await start_local_llm(provider, self.loading_status.emit)  # type: ignore[attr-defined]
            toolset, skills = await self._load_conversation_tools(settings, provider_name)  # type: ignore[attr-defined]
            # Hangup is a voice action. It must not cut off a written goodbye.
            toolset = dataclasses.replace(
                toolset,
                builtin=[t for t in toolset.builtin if t["name"] != "end_conversation"],
            )
            self._toolset = toolset
            prompt = self._compose_session_prompt(settings)  # type: ignore[attr-defined]
            self._text_vision = provider.supports_vision
            if self._text_images and not self._text_vision:
                raise ValueError(
                    "This model does not accept images. Choose a vision model in Settings."
                )
            ai = AIChannel(
                "ai",
                provider=provider,
                system_prompt=prompt,
                memory=within_window(
                    ImageSessionWindow(self._resume_image_entries, vision=self._text_vision),
                    local_window(provider),
                ),
                tool_handler=self._handle_tool_call,  # type: ignore[attr-defined]
                config_provider=self._conversation_turn_config(toolset),  # type: ignore[attr-defined]
                skills=skills,
                # The sentence the chat shows for each call (ToolCall.intent).
                tool_call_intents=True,
                retry_policy=RetryPolicy(
                    max_retries=2, base_delay_seconds=0.5, max_delay_seconds=4.0
                ),
                **reasoning_options(settings, provider_name),
                **toolset.channel_options(),
                **tool_search_options(
                    settings, realtime=False, local_model=provider_name in LOCAL_LLMS
                ),
            )
            self._ai_channel = ai
            session.register_channel(ai)
            if tools_enabled(settings, provider_name):
                session.setup_acp(ai, self._room_id)
            register_tool_intents(session, self._tool_intents)  # type: ignore[attr-defined]
            register_clock_context(session, self)
            self._usage.pricing = _model_pricing(provider)
            channel = DesktopTextChannel(session, self._room_id, self.text_followup.emit)  # type: ignore[attr-defined]
            session.register_channel(channel)
            self._channel = channel
            await ensure_room(kit, self._room_id, channels=("text", "ai"))
            await kit.attach_channel(self._room_id, "text")
            await kit.attach_channel(self._room_id, "ai", category=ChannelCategory.INTELLIGENCE)

            @session.hook(HookTrigger.ON_AI_RESPONSE, HookExecution.ASYNC)
            async def usage(event: Any, context: Any) -> None:
                if event.usage and not app_task_room(context):
                    self._accumulate_usage(dict(event.usage))  # type: ignore[attr-defined]

            self._text_ready = True
            self._emit_session_info(  # type: ignore[attr-defined]
                provider=provider_name,
                model=provider.model_name,
                mode="text",
                models=[
                    {
                        "role": "Conversation · LLM",
                        "provider": provider_name,
                        "model": provider.model_name,
                        "description": "",
                    }
                ],
                tools=toolset.all,
                skills_registry=skills,
            )
            await self._send_text_turn(text)
        except asyncio.CancelledError:
            raise  # stop() owns the teardown of an unfinished setup
        except Exception as exc:
            logger.warning("Text session setup failed: %s", exc)
            await self._fail_start(  # type: ignore[attr-defined]
                str(exc),
                missing=exc.feature if isinstance(exc, FeatureUnavailableError) else "",
                key_missing=isinstance(exc, MissingKeyError),
            )

    async def _send_text_turn(self, text: str) -> None:
        from roomkit.models import InboundMessage

        delivery = _TextDelivery(self)
        self._channel.register_connection(
            "desktop",
            delivery.event,
            room_id=self._room_id,
            stream_send_fn=delivery.stream,
        )
        self._enter_active()  # type: ignore[attr-defined]
        try:
            if self._text_images and not self._text_vision:
                raise ValueError(
                    "This model does not accept images. Choose a vision model in Settings."
                )
            if self._text_images and self._clients.images is not None:
                # The image the next "change it" edits is the one just shared.
                self._clients.images.last = self._text_images[-1]
            result = await self._kit.process_inbound(
                InboundMessage(
                    channel_id="text",
                    sender_id="user",
                    content=message_content(text, self._text_images),
                ),
                room_id=self._room_id,
            )
            if result.blocked or result.error:
                raise RuntimeError(
                    str(result.error or result.reason or "Message could not be sent.")
                )
            if delivery.error:
                raise RuntimeError(delivery.error)
            if not delivery.received:
                raise RuntimeError("No text response was received. Please try again.")
        except asyncio.CancelledError:
            self._safe_emit(self.text_reply_stopped)  # type: ignore[attr-defined]
            raise
        except Exception as exc:
            self._safe_emit(self.text_reply_stopped)  # type: ignore[attr-defined]
            if self._cancelling_text_response:  # type: ignore[attr-defined]
                # Stop was pressed: a delivery roomkit abandons may end in an
                # error of its own (a TimeoutError when its turn outlives the
                # cleanup, 0.107), which is no failure to show.
                logger.info("Text response stopped: %s", exc)
            else:
                logger.warning("Text response failed: %s", exc)
                message = context_overflow(str(exc)) or str(exc)
                self._safe_emit(self.error_occurred, message)  # type: ignore[attr-defined]
        # Reply completion is not a session teardown: apps may still load or run tools.
        if self.state == EngineState.ACTIVE:  # type: ignore[attr-defined]
            self._set_state(EngineState.READY)  # type: ignore[attr-defined]

    async def cancel_response(self) -> None:
        """Stop only this reply. Keep the thread's tools and apps available."""
        if not self._text_ready:
            await self.stop()  # type: ignore[attr-defined]
            return
        if self.state not in (EngineState.CONNECTING, EngineState.ACTIVE):  # type: ignore[attr-defined]
            return
        self._cancelling_text_response = True
        self._set_state(EngineState.STOPPING)  # type: ignore[attr-defined]
        await self._cancel_start()  # type: ignore[attr-defined]
        if self._clients.cli is not None:
            # The cancelled call left its command running, to its timeout.
            self._clients.cli.terminate_all()
        # A full stop (window close, for example) can take over while cancelling.
        if self._cancelling_text_response:
            self._cancelling_text_response = False
            self._set_state(EngineState.READY)  # type: ignore[attr-defined]


class _TextDelivery:
    """Separate text segments around tools, ignoring technical room events."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self.generation = engine._session_generation
        self.partial = ""
        self.received = False
        self.error = ""

    def _emit(self, text: str, final: bool) -> None:
        if (
            text
            and self.engine.state == EngineState.ACTIVE
            and self.engine._session_generation == self.generation
        ):
            self.received = True
            self.engine._safe_emit(self.engine.transcription, text, "assistant", final, "")

    async def event(self, _connection: str, event: Any) -> None:
        from roomkit.models import TextContent

        if event.source.channel_id == "ai" and isinstance(event.content, TextContent):
            self._emit(event.content.body, True)
            self.partial = ""

    async def stream(self, _connection: str, message: Any) -> None:
        if message.type == "stream_chunk":
            self.partial += message.delta
            self._emit(self.partial, False)
        elif message.type == "stream_end":
            if not message.event.metadata.get("_segmented"):
                self._emit(message.event.content.body, True)
            self.partial = ""
        elif message.type == "stream_error":
            self.error = message.error
