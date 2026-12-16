"""Optional local model for scheduled search scenarios. No real web or delivery tools."""

from contextlib import asynccontextmanager

from roomkit import (
    AIChannel,
    ChannelCategory,
    InboundMessage,
    RoomKit,
    TextContent,
    WebSocketChannel,
)
from roomkit.providers.vllm import VLLMConfig, create_vllm_provider


@asynccontextmanager
async def local_model(port, model):
    provider = create_vllm_provider(
        VLLMConfig(
            base_url=f"http://127.0.0.1:{int(port)}/v1",
            model=model,
            api_key="none",
            max_tokens=1600,
        )
    )
    try:
        yield provider
    finally:
        await provider.close()


async def propose(port, model, registry, adapter, pending, skill, zone, turns):
    async with local_model(port, model) as provider, RoomKit() as kit:
        await kit.create_room(room_id="trial")

        async def display(_connection, event):
            if isinstance(event.content, TextContent):
                print("Assistant", event.content.body)

        user = WebSocketChannel("user")
        user.register_connection("console", display, room_id="trial")
        kit.register_channel(user)
        assistant = AIChannel(
            "assistant",
            provider=provider,
            skills=registry,
            tools=[adapter],
            max_tool_rounds=5,
            system_prompt=(
                "Call activate_skill for the relevant skill before responding. "
                "Ask only for missing details, then use manage_automations. "
                "Answer briefly in the user's language. Omit tool narration. "
                f"Local time zone {zone}. Available tools for this skill are "
                "web_search and web_fetch. A proposed task is pending local approval."
            ),
        )
        kit.register_channel(assistant)
        await kit.attach_channel("trial", "user")
        await kit.attach_channel("trial", "assistant", category=ChannelCategory.INTELLIGENCE)
        for message in turns:
            assert not pending, "Requested approval before collecting all requirements"
            print("User", message)
            result = await kit.process_inbound(
                InboundMessage(
                    channel_id="user", sender_id="tester", content=TextContent(body=message)
                ),
                room_id="trial",
            )
            assert not result.error, result.error
        assert skill in assistant.active_skill_names("trial")
    assert len(pending) == 1
    return pending[0]
