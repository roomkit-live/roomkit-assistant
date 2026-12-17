"""Voice output for authorized private WhatsApp chats."""

from __future__ import annotations

import asyncio
import re
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any

from roomkit_assistant.engine_vc_helpers import build_tts_filter
from roomkit_assistant.tts import create_tts_provider, is_cached_tts, prepare_tts, tts_cache_key
from roomkit_assistant.whatsapp_access import PrivateChat
from roomkit_assistant.whatsapp_interactions import Choice, Turn

FALLBACK = "Voice unavailable. Replied in text. Check Conversation → Speak and WhatsApp."
UNCONFIRMED = "Voice note unconfirmed. Check WhatsApp before trying again."
_SECONDS = 120
_COMMAND = re.compile(r"^/(voice|vocal|text|texte)(?:\s+|$)", re.I)
# Only a request at the edge of the sender's own text or transcript can
# change delivery for one turn. Neither model output nor photo data can.
_REQUEST = re.compile(
    r"\b(?:r[ée]ponds?(?:[- ]moi)?|r[ée]ponse|r[ée]pondre|reply|answer|respond)"
    r"\s+(?:en |par |à l['’]|in |by |with |using )(?:une |a )?"
    r"(?P<mode>note vocale|vocal|audio|voice(?: note)?|texte?|[ée]crit)\b",
    re.I,
)
_CODE = re.compile(r"\x60{3}[\s\S]*?(?:\x60{3}|$)|\x60[^\x60\n]+\x60")
_LINK = re.compile(r"\[([^\]\n]+)\]\(https?://[^)\s]+\)", re.I)
_REFERENCE = re.compile(
    r"https?://[^\s]+|www\.\S+|\b[\w.+-]+@[\w.-]+\.\w+\b|"
    r"(?<!\w)\+?\d(?:[ .()-]?\d){5,}\b|^\s*\|.+\|\s*$",
    re.I | re.M,
)


def supported(source: Any) -> bool:
    return callable(getattr(source, "send_voice_note", None))


def request(chat: PrivateChat | None, text: str, *, voice: bool) -> tuple[str, str]:
    """Resolve a single reply. Text-only is the default and never invokes TTS."""
    if not chat or chat.reply_mode == "text":
        return "text", text
    if command := _COMMAND.match(text.lstrip()):
        mode = "text" if command[1].lower().startswith("text") else "voice"
        return mode, text.lstrip()[command.end() :].strip() or text
    for phrase in _REQUEST.finditer(text):
        before = text[: phrase.start()].strip().casefold()
        after = text[phrase.end() :].strip(" .!?,…")
        prefix = before.rstrip(",")
        if prefix in {
            "",
            chat.name.casefold(),
            "please",
            "s'il te plaît",
            "s’il te plaît",
            "peux-tu me",
            "peux tu me",
            "tu peux me",
            "can you",
            "could you",
        } or (not after and before.endswith((".", "?", "!", ","))):
            mode = phrase["mode"].casefold()
            return ("text" if mode.startswith(("text", "écrit", "ecrit")) else "voice"), text
    if chat.reply_mode == "adaptive":
        return ("voice" if voice else "text"), text
    return chat.reply_mode, text


def _prose(text: str, settings: dict) -> tuple[str, bool]:
    """Keep exact references in writing and omit them from the speech service."""
    prose = _LINK.sub(r"\1", _CODE.sub(" ", text))
    prose = _REFERENCE.sub(" ", prose)
    written = prose != text
    prose = re.sub(r"(?m)^\s*(?:#{1,6}|[-*>])\s+", "", prose)
    prose = prose.replace("**", "").replace("__", "").replace("~~", "")
    prose = build_tts_filter(settings)(prose).strip()
    return prose, written


@dataclass(frozen=True)
class Note:
    pcm: bytes
    rate: int
    transcript: str
    written: bool


class Speaker:
    """Keep at most one local voice per listener. Cloud connections last one turn."""

    def __init__(self) -> None:
        self._local: tuple[tuple, Any, int] | None = None

    @staticmethod
    async def _close(provider: Any) -> None:
        try:
            async with asyncio.timeout(5):
                await provider.close()
        except Exception:
            # An SDK error can contain private speech or credentials.
            pass

    async def close(self) -> None:
        local, self._local = self._local, None
        if local:
            await self._close(local[1])

    async def _provider(self, settings: dict, turn: Turn) -> tuple[Any, int]:
        name = settings.get("vc_tts_provider", "pocket")
        key = tts_cache_key(settings, name, settings.get("inference_device", "cpu"))
        if self._local and self._local[0] == key:
            return self._local[1], self._local[2]
        await self.close()
        await prepare_tts(name, settings)
        if not turn.allowed():
            raise ValueError("Chat closed")
        provider, rate = create_tts_provider(name, settings)
        if is_cached_tts(name):
            self._local = key, provider, rate
        return provider, rate

    async def prepare(
        self, turn: Turn, settings: dict, answer: str | Choice, mode: str
    ) -> tuple[Note | None, str]:
        if turn.spoken:
            try:
                return await self.render(turn, settings, answer, mode), ""
            except Exception:
                await self.close()
                return None, FALLBACK
        return None, FALLBACK if mode != "text" else ""

    async def render(
        self, turn: Turn, settings: dict, answer: str | Choice, mode: str
    ) -> Note | None:
        if not turn.private_chat or not turn.spoken or not turn.allowed():
            return None
        body = answer.question if isinstance(answer, Choice) else answer
        prose, written = _prose(body, settings)
        if not any(c.isalnum() for c in prose):
            return None
        if len(prose) > 1800:
            raise ValueError("Reply too long for a voice note")
        await turn.activity.recording()
        if not turn.allowed():
            return None
        async with asyncio.timeout(_SECONDS):
            provider, rate = await self._provider(settings, turn)
            try:
                if not turn.allowed():
                    return None
                pcm = bytearray()
                async with aclosing(provider.synthesize_stream(prose)) as chunks:
                    async for chunk in chunks:
                        if not turn.allowed():
                            return None
                        if not chunk.data:
                            continue
                        if (
                            rate not in (8000, 12000, 16000, 24000, 48000)
                            or chunk.sample_rate != rate
                            or chunk.channels != 1
                            or chunk.format not in ("pcm_s16le", "pcm")
                            or len(pcm) + len(chunk.data) > _SECONDS * rate * 2
                        ):
                            raise ValueError("Unsupported speech audio")
                        pcm.extend(chunk.data)
                if not pcm or len(pcm) % 2:
                    raise ValueError("Invalid speech audio")
            finally:
                if not self._local:
                    await self._close(provider)
        return Note(
            bytes(pcm), rate, prose, written or mode == "both" or isinstance(answer, Choice)
        )


@dataclass(frozen=True)
class Delivery:
    """One acknowledged exchange, even when both formats were requested."""

    body: str
    message_id: str
    warning: str = ""
    voice_id: str = ""
    card: bool = False


async def deliver(turn: Turn, answer: str | Choice, note: Note | None, warning: str) -> Delivery:
    """An uncertain audio send must never cause a duplicate text-only retry."""
    voice_id = ""
    if note and turn.allowed():
        rejected = False
        try:
            result = await turn.source.send_voice_note(
                turn.recipient, note.pcm, sample_rate=note.rate
            )
            if result.success and result.provider_message_id:
                voice_id = result.provider_message_id
                if not note.written:
                    return Delivery(
                        answer if isinstance(answer, str) else note.transcript, voice_id
                    )
            elif result.error in {
                "whatsapp_upload_failed",
                "invalid_content",
                "whatsapp_rejected",
                "whatsapp_unavailable",
            }:
                rejected = True
        except Exception:
            # A transport exception does not prove that the recipient got nothing.
            pass
        if not voice_id:
            if not rejected and not note.written:
                return Delivery("", "", UNCONFIRMED)
            warning = FALLBACK if rejected else UNCONFIRMED
    if not turn.allowed():
        return Delivery("", "")
    try:
        if isinstance(answer, Choice):
            result = await turn.source.send_rich(turn.recipient, answer.card())
            body = answer.transcript
        else:
            result = await turn.source.send_text(turn.recipient, answer)
            body = answer
        if result.success and result.provider_message_id:
            return Delivery(
                body, result.provider_message_id, warning, voice_id, isinstance(answer, Choice)
            )
    except Exception:
        pass
    if voice_id and note:
        return Delivery(note.transcript, voice_id, "Voice sent. Written reply unconfirmed.")
    return Delivery("", "", "Reply unconfirmed. Check WhatsApp before trying again.")
