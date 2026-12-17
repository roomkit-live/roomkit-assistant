"""Prepare an authorized WhatsApp attachment in memory for one turn."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QBuffer, QIODevice, QSize, Qt
from PySide6.QtGui import QImageReader
from roomkit.models import InboundMessage, TextContent
from roomkit.voice import AudioFrame

from roomkit_assistant.features import STT_PROVIDER_FEATURES, require
from roomkit_assistant.images import MAX_EDGE, ImageAttachment
from roomkit_assistant.text_chat import image_chat_unavailable
from roomkit_assistant.vc_stt import CLOUD_STT_BUILDERS

UPDATE = "Update roomkit-providers to use WhatsApp photos and voice notes."
VISION = "Choose a vision model in Conversation → Text chat for WhatsApp photos."
SPEECH = "Check speech recognition in Conversation → Listen for WhatsApp voice notes."


class MediaError(Exception):
    """Safe feedback for the owner. Never include media or provider exceptions."""


def _photo(data: bytes) -> ImageAttachment:
    if not 0 < len(data) <= 8 * 1024 * 1024 or not data.startswith(b"\xff\xd8\xff"):
        raise ValueError
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.ReadOnly)
    reader = QImageReader(buffer, b"jpeg")
    reader.setAutoDetectImageFormat(False)
    size = reader.size()
    if size.isEmpty() or size.width() * size.height() > 48_000_000:
        raise ValueError
    reader.setAutoTransform(True)
    if max(size.width(), size.height()) > MAX_EDGE:
        reader.setScaledSize(size.scaled(QSize(MAX_EDGE, MAX_EDGE), Qt.KeepAspectRatio))
    return ImageAttachment.from_image(reader.read(), "photo.jpg")


def _recognizer(settings: dict) -> Any:
    """Use the configured speech recognizer without opening a microphone or a call."""
    name = settings.get("vc_stt_provider", "local")
    if name == "mlx_audio":
        from roomkit_assistant import mlx_stt

        # A complete recording needs only the batch recognizer. The Voice Channel
        # feature probe also requires a streaming adapter for microphone previews.
        return mlx_stt.build(*mlx_stt.selection({**settings, "vc_stt_previews": False}))
    if feature := STT_PROVIDER_FEATURES.get(name):
        require(feature)
    if builder := CLOUD_STT_BUILDERS.get(name):
        return builder(settings, lambda _: None)
    if name == "local" and settings.get("vc_stt_model"):
        from roomkit.voice.stt import SherpaOnnxSTTProvider

        from roomkit_assistant.model_manager import build_stt_config

        config = build_stt_config(
            settings["vc_stt_model"],
            settings.get("stt_language", ""),
            translate=settings.get("stt_translate", False),
            provider=settings.get("inference_device", "cpu"),
        )
        return SherpaOnnxSTTProvider(config)
    raise MediaError(SPEECH)


async def prepare(
    settings: dict,
    source: Any,
    message: InboundMessage,
    allowed: Callable[[], bool],
    *,
    private: bool = False,
) -> tuple[str, ImageAttachment | None]:
    group = not private
    kind = message.metadata.get("group_media" if group else "private_media")
    if (
        message.metadata.get("is_group") is not group
        or not isinstance(message.content, TextContent)
        or kind not in ("photo", "voice")
    ):
        raise MediaError("Unsupported WhatsApp attachment.")
    if kind == "photo" and image_chat_unavailable(settings):
        raise MediaError(VISION)
    if (
        kind == "voice"
        and settings.get("vc_stt_provider", "local") == "local"
        and not settings.get("vc_stt_model")
    ):
        raise MediaError(SPEECH)
    if not allowed():
        return "", None
    try:
        download = source.download_private_media if private else source.download_group_media
        data = await download(message)
    except Exception:
        raise MediaError("Could not download the WhatsApp attachment. Check the link.") from None
    if not allowed():
        return "", None
    if kind == "photo":
        try:
            image = await asyncio.to_thread(_photo, data)
        except Exception:
            raise MediaError("Could not open the WhatsApp photo.") from None
        return message.content.body.strip() or "📷", image

    if not data or len(data) % 2 or len(data) > 120 * 32000:
        raise MediaError("Invalid WhatsApp voice note.")
    try:
        stt = _recognizer(settings)
        try:
            if not allowed():
                return "", None
            result = await stt.transcribe(AudioFrame(data=data, sample_rate=16000, channels=1))
            text = result.text.strip()
        finally:
            async with asyncio.timeout(5):
                await stt.close()
    except Exception:
        raise MediaError(SPEECH) from None
    if not text or len(text) > 4096:
        raise MediaError("Could not transcribe the WhatsApp voice note. Try a shorter message.")
    return text, None
