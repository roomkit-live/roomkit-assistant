"""Agent identities and model preferences. Assignments live with each channel."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from roomkit_assistant.account_config import upgrade_grants
from roomkit_assistant.native_realtime import FISH_MODEL, check_fish_voice
from roomkit_assistant.providers import MODEL_FIELDS

CONVERSATION = "conversation"
# Empty keeps the existing settings of the WhatsApp conversation.
WhatsAppAgentId = Annotated[str, Field(pattern=r"^(?:[0-9a-f]{32})?$")]
LIBRARY_ERROR = "Could not read Agent profiles. Saved profiles have been left unchanged."

# Only these two preferences can override a provider's Conversation configuration.
VOICE_KEYS = {
    "openai_live": ("openai_live_model", "openai_live_voice"),
    "openai": ("openai_model", "openai_voice"),
    "gemini": ("model", "voice"),
    "xai": ("xai_model", "xai_voice"),
    "fish_audio": ("fish_audio_model", "fish_audio_voice"),
}


def valid_name(name: str) -> bool:
    return (
        bool(name.strip())
        and len(name) <= 60
        and name.isprintable()
        and name.strip().casefold() != CONVERSATION
    )


def valid_text_model(model: str) -> bool:
    # Model IDs and local file paths are allowed. Endpoints stay in Conversation.
    return (
        bool(model)
        and model == model.strip()
        and model.isprintable()
        and len(model) <= 1024
        and "://" not in model
    )


class AgentMemory(BaseModel):
    """Limits on each channel's own history. A profile never holds the history itself."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    desktop: Literal["inherit", "session"] = "inherit"
    owner: Literal["inherit", "session", "off"] = "inherit"
    guests: Literal["session", "off"] = "session"
    groups: Literal["inherit", "replies", "off"] = "inherit"


Decision = Literal["allow", "ask", "deny"]


class ToolRule(BaseModel):
    """An unattended call may never be less restricted than a conversation."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    conversation: Decision = "allow"
    autonomous: Decision = "deny"

    @model_validator(mode="after")
    def _validate(self) -> Self:
        if self.conversation == "deny" and self.autonomous != "deny":
            raise ValueError("A blocked tool cannot run autonomously")
        if self.conversation == "ask" and self.autonomous == "allow":
            raise ValueError("This tool requires confirmation")
        return self


DEFAULT_RULE = ToolRule()
DENIED = ToolRule(conversation="deny")
Operation = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class ToolPermissions(BaseModel):
    """Sparse overrides on selected grants. Operation keys are local to one integration."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    rules: dict[str, ToolRule] = Field(default_factory=dict)
    operations: dict[str, dict[Operation, ToolRule]] = Field(default_factory=dict)

    def rule(self, key: str, operation: str = "") -> ToolRule:
        default = self.rules.get(key, DEFAULT_RULE)
        if operation:
            return self.operations.get(key, {}).get(operation, default)
        return default

    @model_validator(mode="after")
    def _validate(self) -> Self:
        for key in self.rules.keys() | self.operations.keys():
            if key.startswith(("mcp:", "account:")):
                if self.rule(key).autonomous != "deny":
                    raise ValueError("Autonomy requires an explicit operation")
            elif key in self.operations or key.startswith(("skill:", "acp:")):
                raise ValueError("Not a callable tool")
        return self


class AgentProfile(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    id: str = Field(pattern=r"^(conversation|[0-9a-f]{32})$")
    revision: int = Field(default=1, ge=1)
    name: str
    text_provider: str = ""
    text_model: str = ""
    provider: str = ""
    model: str = ""
    voice: str = ""
    # These instructions can include an introduction or a callback policy.
    # Never use them as the agent's general prompt on another channel.
    call_instructions: str = ""
    # Optional additions to the original library format, independent of call instructions.
    display_name: str = Field(default="", max_length=60, pattern=r"^[^\r\n]*$")
    instructions: str = ""
    personality: str = ""
    tools: tuple[str, ...] = ()
    permissions: ToolPermissions = ToolPermissions()
    memory: AgentMemory = AgentMemory()
    # Shared with guests and groups. Desktop and outgoing instructions stay private.
    whatsapp_instructions: str = ""
    whatsapp_call_text: bool = False

    @field_validator("tools")
    @classmethod
    def _legacy_account_grants(cls, tools: tuple[str, ...]) -> tuple[str, ...]:
        return upgrade_grants(tools)

    def text_settings(self, settings: dict) -> dict:
        """Override only the model on this chat. Keep credentials and tuning shared."""
        if not self.text_provider:
            return settings
        return {
            **settings,
            "text_llm_provider": self.text_provider,
            f"text_{self.text_provider}_model": self.text_model,
            "_text_agent_id": self.id,
        }

    @property
    def voice_summary(self) -> str:
        if not self.provider:
            return "Follows Conversation voice settings"
        return f"{self.model} · {self.voice or 'Default voice'}"

    @model_validator(mode="after")
    def _validate(self) -> Self:
        if (self.text_provider or self.text_model) and (
            self.text_provider not in MODEL_FIELDS or not valid_text_model(self.text_model)
        ):
            raise ValueError("A text override requires a provider and a model")
        if (self.permissions.rules.keys() | self.permissions.operations.keys()) - set(self.tools):
            raise ValueError("Permissions require a selected tool")
        if self.id == CONVERSATION:
            if self.name != "Conversation" or self.provider:
                raise ValueError("Conversation must follow the current voice settings")
            if (
                self.text_provider
                or self.memory != AgentMemory()
                or self.instructions
                or self.display_name
                or self.personality
                or self.tools
                or self.whatsapp_instructions
                or self.whatsapp_call_text
            ):
                raise ValueError("Conversation follows the global defaults")
        elif not valid_name(self.name):
            raise ValueError("Invalid agent name")
        if self.provider == "fish_audio":
            if self.model != FISH_MODEL:
                raise ValueError("Invalid Fish Audio realtime model")
            check_fish_voice(self.voice)
        elif self.provider:
            if self.provider not in VOICE_KEYS or not all(
                value and value.isprintable() and len(value) <= 256
                for value in (self.model, self.voice)
            ):
                raise ValueError("Invalid agent voice settings")
        elif self.voice or self.model:
            raise ValueError("A voice override requires a provider")
        return self


class AgentLibrary(BaseModel):
    """The first entry always follows Conversation, even without any custom agents."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    version: Literal[1] = 1
    profiles: tuple[AgentProfile, ...] = (AgentProfile(id=CONVERSATION, name="Conversation"),)

    @model_validator(mode="after")
    def _validate(self) -> Self:
        if not self.profiles or self.profiles[0].id != CONVERSATION:
            raise ValueError("Missing Conversation profile")
        if len({p.id for p in self.profiles}) != len(self.profiles) or len(
            {p.name.strip().casefold() for p in self.profiles}
        ) != len(self.profiles):
            raise ValueError("Duplicate agent profile")
        return self

    def by_id(self) -> dict[str, AgentProfile]:
        return {p.id: p for p in self.profiles}

    @classmethod
    def read(cls, raw: object) -> Self:
        if raw == "":
            return cls()
        if not isinstance(raw, str):
            raise ValueError(LIBRARY_ERROR)
        try:
            library = cls.model_validate_json(raw)
        except ValueError:
            raise ValueError(LIBRARY_ERROR) from None
        if not {"profiles", "version"} <= library.model_fields_set:
            raise ValueError(LIBRARY_ERROR)
        return library
