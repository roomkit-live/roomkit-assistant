"""Private introductions for newly saved WhatsApp approvals, without a model call."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QLocale
from roomkit.sources import SourceStatus

from roomkit_assistant import (
    whatsapp_agents,
    whatsapp_calls,
    whatsapp_media,
    whatsapp_search,
    whatsapp_voice,
)
from roomkit_assistant.features import STT_PROVIDER_FEATURES, is_available
from roomkit_assistant.model_catalog import is_model_downloaded
from roomkit_assistant.providers import llm_settings, tools_enabled
from roomkit_assistant.whatsapp_access import (
    Access,
    Identity,
    Owner,
    OwnerChat,
    PrivateChat,
    Sender,
)
from roomkit_assistant.whatsapp_guests import Guests

logger = logging.getLogger(__name__)
_APPROVAL = tuple[str, Identity]
_UNCONFIRMED = "Welcome unconfirmed. Check WhatsApp. It won't be sent again automatically."


def speech_configured(settings: dict) -> bool:
    provider = settings.get("vc_stt_provider", "local")
    if provider == "mlx_audio":
        from roomkit_assistant import mlx_stt

        try:
            mlx_stt.selection(settings)
            return True
        except (OSError, ValueError):
            return False
    feature = STT_PROVIDER_FEATURES.get(provider)
    if not feature or not is_available(feature):
        return False
    if provider == "local":
        return is_model_downloaded(settings.get("vc_stt_model", ""))
    required = {
        "deepgram": ("deepgram_api_key",),
        "gradium": ("gradium_api_key",),
        "azure_mai": ("azure_speech_api_key", "azure_mai_endpoint"),
        "gemini": ("api_key",),
        "meta": ("meta_api_key",),
    }
    return provider in required and all(settings.get(key) for key in required[provider])


def introduction(
    settings: dict, profile: PrivateChat | Guests, *, media: bool, voice_replies: bool = False
) -> str:
    language = settings.get("stt_language") or QLocale.system().name()
    french = str(language).lower().startswith("fr")
    name = profile.name
    owner = isinstance(profile, OwnerChat)
    if french:
        role = "ton assistant IA personnel" if owner else "un assistant IA"
        lines = [
            f"Salut 👋 Je suis {name}, {role}.",
            "Je peux répondre à tes questions, résumer un texte ou t’aider à écrire un message.",
        ]
    else:
        role = "your personal AI assistant" if owner else "an AI assistant"
        lines = [
            f"Hey! 👋 I'm {name}, {role}.",
            "You can text me here to ask a question, summarize text, or draft a message.",
        ]
    if isinstance(profile, PrivateChat):
        if media and profile.photos and not whatsapp_media.image_chat_unavailable(settings):
            lines.append(
                "📷 Envoie-moi une photo avec ta question."
                if french
                else "📷 Send me a photo with your question."
            )
        if media and profile.voice_notes and speech_configured(settings):
            lines.append(
                "🎙️ Envoie-moi une note vocale de 2 minutes maximum."
                if french
                else "🎙️ Send a voice note up to 2 minutes long."
            )
        if voice_replies and profile.reply_mode != "text":
            lines.append(
                "🔊 Commence un message par /voice ou /text pour choisir le format de ma réponse."
                if french
                else "🔊 Start a message with /voice or /text to choose how I reply."
            )
        if profile.incoming_calls and whatsapp_calls.backend() is not None:
            lines.append(
                "📞 Appelle-moi ici en audio pour discuter en direct."
                if french
                else "📞 Call me here on WhatsApp to talk live."
            )
            if profile.call_text != "off":
                lines.append(
                    "💬 Pendant l’appel, je peux t’envoyer les détails ici par écrit."
                    if french
                    else "💬 While we talk, I can text you the details here."
                )
        if profile.web_search:
            config = llm_settings(settings, "text")
            if (
                tools_enabled(config, config.get("vc_llm_provider", "anthropic"))
                and whatsapp_search.configured(settings) is not None
            ):
                lines.append(
                    "🔎 Je peux faire des recherches sur le Web."
                    if french
                    else "🔎 I can search the web."
                )
    lines.append("Par quoi veux-tu commencer ?" if french else "What would you like to try first?")
    return "\n\n".join((lines[0], "\n".join(lines[1:-1]), lines[-1]))


class Welcomes:
    """One slot's live approval changes. Never persist addresses or replay on startup."""

    def __init__(self) -> None:
        self._previous: set[_APPROVAL] | None = None
        self._drafts: dict[_APPROVAL, Sender] = {}
        self._pending: dict[_APPROVAL, Sender | None] = {}
        self._expiry: asyncio.TimerHandle | None = None
        self.guest_updates: dict[_APPROVAL, str] = {}
        self.owner_problem = ""
        self.guest_problem = ""

    def stage(self, grant: str, identity: Identity, sender: Sender) -> None:
        # Keep the verified transport address only until the settings are applied.
        if grant and identity.matches(sender):
            self._drafts[grant, identity] = sender

    def discard(self, grant: str, identity: Identity) -> None:
        self._drafts.pop((grant, identity), None)

    def sync(self, access: Access | None, owner: OwnerChat | None, guests: Guests | None) -> None:
        current: set[_APPROVAL] = set()
        if owner and access and access.owner:
            current.add((owner.grant, access.owner))
        if guests:
            current.update((guests.grant, guest) for guest in guests.approved)
        if self._previous != current:
            self.owner_problem = self.guest_problem = ""
        for key in self.guest_updates.keys() - current:
            del self.guest_updates[key]
        for key in self._pending.keys() - current:
            del self._pending[key]
        if self._previous is not None:
            for key in current - self._previous:
                self._pending[key] = self._drafts.get(key)
        self._previous = current
        self._drafts.clear()
        self._schedule_expiry()

    def approved_request(self, grant: str, guest: Identity, sender: Sender) -> None:
        """Record just this saved approval. Keep unrelated Settings drafts untouched."""
        key = (grant, guest)
        if self._previous is None or key in self._previous or not guest.matches(sender):
            return
        self._previous.add(key)
        self._pending[key] = sender
        self.guest_updates[key] = "Sending welcome…"
        self._schedule_expiry()
        logger.info("WhatsApp guest request approved, welcome queued")

    def _schedule_expiry(self) -> None:
        # Also bound address lifetime if no listener starts (missing model or link).
        if self._pending and not self._expiry:
            self._expiry = asyncio.get_event_loop().call_later(60, self.expire)
        if not self._pending:
            self._cancel_expiry()

    def _cancel_expiry(self) -> None:
        if self._expiry:
            self._expiry.cancel()
            self._expiry = None

    def expire(self) -> None:
        self._cancel_expiry()
        for key in self._pending:
            self._failed(key, "Welcome not sent. Check Text chat and the WhatsApp link.")
        self._pending.clear()

    @property
    def pending(self) -> bool:
        return bool(self._pending)

    async def deliver(
        self,
        source: Any,
        allowed: Callable[[], bool],
        owner: OwnerChat | None,
        guests: Guests | None,
        owner_number: str,
        settings: dict,
        *,
        media: bool,
        text_unavailable: Callable[[dict], str] | None = None,
    ) -> None:
        # Approvals added during a wait belong to the next pass with an updated policy.
        batch = list(self._pending)
        # The source's start() runs until disconnection. Never open another session.
        while self._pending and source.status != SourceStatus.CONNECTED:  # noqa: ASYNC110
            await asyncio.sleep(0.05)
        for key in batch:
            if (
                key not in self._pending
                or not allowed()
                or source.status != SourceStatus.CONNECTED
            ):
                return
            grant, identity = key
            # Consume before submitting. A lost acknowledgement may mean delivery.
            sender = self._pending.pop(key)
            if not self._pending:
                self._cancel_expiry()
            if isinstance(identity, Owner):
                if not owner or owner.grant != grant:
                    continue
                profile: PrivateChat = owner
                sender = sender or Sender.from_number(owner_number)
            else:
                if not guests or guests.grant != grant or identity not in guests.approved:
                    continue
                profile = guests.chat_for(identity)
            recipient = identity.recipient(sender) if sender else ""
            if not recipient:
                self._failed(key, "Welcome not sent. No verified address is available.")
                continue
            try:
                scoped, profile = whatsapp_agents.private(settings, profile)
                if text_unavailable and text_unavailable(scoped):
                    self._failed(key, "Welcome not sent. Check the chat model for this agent.")
                    continue
                body = introduction(
                    scoped, profile, media=media, voice_replies=whatsapp_voice.supported(source)
                )
                if not allowed():
                    return
                result = await source.send_text(recipient, body)
                if result.success and result.provider_message_id:
                    if key in self.guest_updates:
                        self.guest_updates[key] = "Welcome sent."
                        logger.info("WhatsApp guest welcome acknowledged by server")
                    continue
            except whatsapp_agents.UnavailableError:
                self._failed(key, whatsapp_agents.MISSING)
            except asyncio.CancelledError:
                if key in self.guest_updates:
                    self._failed(key, _UNCONFIRMED)
                raise
            except Exception:
                # Never expose recipient addresses or transport errors in the UI.
                pass
            if allowed() or key in self.guest_updates:
                self._failed(key, _UNCONFIRMED)

    def _failed(self, key: _APPROVAL, reason: str) -> None:
        _, identity = key
        if key in self.guest_updates:
            self.guest_updates[key] = reason
            logger.warning("WhatsApp guest welcome failed. %s", reason)
        if isinstance(identity, Owner):
            self.owner_problem = reason
        else:
            self.guest_problem = f"Guest ••••{identity.suffix}. {reason}"
