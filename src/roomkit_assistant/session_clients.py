"""Clients owned by a single conversation, outside RoomKit's channels."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from roomkit.providers.ai import AIProvider

    from roomkit_assistant.cli_tools import CliToolManager
    from roomkit_assistant.image_generation import ImageStudio
    from roomkit_assistant.mcp_manager import MCPManager
    from roomkit_assistant.phone_tools import PhoneTools
    from roomkit_assistant.session_cleanup import SessionCleanup
    from roomkit_assistant.vc_agent import VCAgent


@dataclass
class SessionClients:
    phone: PhoneTools | None = None
    vc_agent: VCAgent | None = None
    ai_provider: AIProvider | None = None
    images: ImageStudio | None = None
    mcp: MCPManager | None = None
    cli: CliToolManager | None = None

    async def before_detach(self, cleanup: SessionCleanup) -> None:
        # Stop pending approvals and calls while their channels still exist.
        phone, self.phone = self.phone, None
        if phone is not None:
            with cleanup.step("phone"):
                await phone.close()

    async def after_detach(self, cleanup: SessionCleanup) -> None:
        # With no turns running, close the agent before its underlying provider.
        if self.vc_agent is not None:
            with cleanup.step("voice agent"):
                await self.vc_agent.close()
        if self.ai_provider is not None:
            with cleanup.step("LLM"):
                await self.ai_provider.close()
        if self.images is not None:
            with cleanup.step("images"):
                await self.images.close()
        if self.mcp is not None:
            with cleanup.step("MCP"):
                await self.mcp.close_all()
        if self.cli is not None:
            with cleanup.step("CLI"):
                self.cli.terminate_all()
