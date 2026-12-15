"""Anthropic AI provider factory."""

from __future__ import annotations

from collections.abc import AsyncIterator

from roomkit.providers.ai import AIContext, AITool, StreamEvent
from roomkit.providers.anthropic import AnthropicAIProvider, AnthropicConfig

from roomkit_assistant.missing_key import MissingKeyError

_COMBINATORS = ("oneOf", "allOf", "anyOf")


def _request_tool(tool: AITool) -> AITool:
    """Claude rejects these keywords at the root, even for deferred tools."""
    if not any(key in tool.parameters for key in _COMBINATORS):
        return tool

    # An empty JSON Schema matches every input, so "then" always applies.
    # Move an existing conditional as a unit alongside the constraints.
    # Keep properties, required fields and reference definitions at the root.
    schema = tool.parameters.copy()
    keys = (*_COMBINATORS, "if", "then", "else")
    constraints = {key: schema.pop(key) for key in keys if key in schema}
    schema.update({"if": {}, "then": constraints})
    return tool.model_copy(update={"parameters": schema})


class _AssistantAnthropicProvider(AnthropicAIProvider):
    def generate_structured_stream(self, context: AIContext) -> AsyncIterator[StreamEvent]:
        # RoomKit also routes generate() and generate_stream() through here.
        # Its tool validation and other providers keep the original schemas.
        if context.tools:
            tools = [_request_tool(tool) for tool in context.tools]
            context = context.model_copy(update={"tools": tools})
        return super().generate_structured_stream(context)


def create(settings: dict) -> AnthropicAIProvider:
    """Create an Anthropic AI provider from settings."""
    api_key = settings.get("anthropic_api_key", "")
    if not api_key:
        raise MissingKeyError("Anthropic API key is required. Open Settings to enter it.")
    return _AssistantAnthropicProvider(
        AnthropicConfig(
            api_key=api_key,
            model=settings.get("vc_anthropic_model", "claude-sonnet-5-5"),
        )
    )
