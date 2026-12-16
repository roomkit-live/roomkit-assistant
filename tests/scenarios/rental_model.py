"""Optional local model for the rental scenario. No real web or delivery tools."""

import os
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

TURNS = [
    "Demande-moi la zone, le budget charges comprises et mes critères. Chaque matin, "
    "envoie-moi les liens et les prix des nouvelles annonces de location qui correspondent. "
    "Envoie-moi un message uniquement s’il y a un résultat.",
    "levis, quebec, budget 2800 dollars, 5 et demi plus, animaux, non meublé",
    "Tous les matins à 8 h, heure de Lévis. En dollars canadiens, chauffage, électricité, "
    "eau chaude et tous les frais obligatoires compris. Les animaux doivent être acceptés.",
]


@asynccontextmanager
async def local_model(port):
    provider = create_vllm_provider(
        VLLMConfig(
            base_url=f"http://127.0.0.1:{int(port)}/v1",
            model=os.environ["ROOMKIT_RENTAL_MODEL"],
            api_key="none",
            max_tokens=1600,
        )
    )
    try:
        yield provider
    finally:
        await provider.close()


async def propose(port, registry, adapter, pending):
    async with local_model(port) as provider, RoomKit() as kit:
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
                "Call activate_skill for rental-watch before the first reply. "
                "Answer briefly in the user's language. Omit tool narration. "
                "Local time zone America/Toronto. Available tools for this skill are "
                "web_search and web_fetch. A proposed task is pending local approval."
            ),
        )
        kit.register_channel(assistant)
        await kit.attach_channel("trial", "user")
        await kit.attach_channel("trial", "assistant", category=ChannelCategory.INTELLIGENCE)
        for message in TURNS:
            assert not pending, "Requested approval before collecting all requirements"
            print("User", message)
            result = await kit.process_inbound(
                InboundMessage(
                    channel_id="user", sender_id="tester", content=TextContent(body=message)
                ),
                room_id="trial",
            )
            assert not result.error
            assert "rental-watch" in assistant.active_skill_names("trial")
    assert len(pending) == 1
    return pending[0]
