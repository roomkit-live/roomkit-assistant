"""One optional, encrypted snapshot of the verified owner's recent private turns."""

from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import TypeAdapter
from roomkit.providers.ai import AIImagePart, AIMessage, AITextPart

from roomkit_assistant import paths
from roomkit_assistant.images import ImageAttachment
from roomkit_assistant.secret_store import get_secret_store
from roomkit_assistant.whatsapp_access import OwnerChat
from roomkit_assistant.whatsapp_accounts import Slot
from roomkit_assistant.whatsapp_media import OWNER_PHOTOS, PhotoTarget

EXCHANGES = 12
UNAVAILABLE = (
    "Could not open saved memory. Check the system keyring or clear memory. "
    "Chat continues in this session."
)
WRITE_FAILED = "Could not save private memory. Check disk space and the system keyring."
DELETE_FAILED = "Could not erase saved private memory. Check file permissions."
# Two re-encoded 4 MiB images as base64, plus captions, transcripts and replies.
_LIMIT = 14 * 1024 * 1024
_NONCE = 12
_Turn = tuple[str, str, str | None]
_FORMAT = TypeAdapter(tuple[list[_Turn], PhotoTarget | None])


def _path(slot: Slot) -> Path:
    return paths.data_dir() / "whatsapp-memory" / f"{slot.value}.bin"


def _scope(slot: Slot, chat: OwnerChat) -> bytes:
    # A grant includes the link, verified owner and verification revision.
    identity = f"v1/{slot.value}/{chat.grant}/{chat.photos}/{chat.voice_notes}"
    if chat.agent_id:
        identity += f"/agent/{chat.agent_id}"
    return hashlib.sha256(identity.encode("ascii")).digest()


def prune(slot: Slot, keep: OwnerChat | None = None) -> bool:
    """Forget revoked snapshots even if the WhatsApp listener is stopped."""
    path = _path(slot)
    try:
        if keep and keep.remember and path.is_file():
            scope = _scope(slot, keep)
            with path.open("rb") as saved:
                if saved.read(len(scope)) == scope:
                    return True
        path.unlink(missing_ok=True)
        return True
    except OSError:
        return False


class Memory:
    """The GUI thread owns the key and commits writes after checking consent again."""

    def __init__(self, slot: Slot, chat: OwnerChat) -> None:
        if not chat.remember:
            raise ValueError("Private memory is off")
        self.path = _path(slot)
        self._scope = _scope(slot, chat)
        self._photos = chat.photos
        key = get_secret_store().encryption_key(
            slot.key("whatsapp-private-memory"), create=not self.path.exists()
        )
        self._cipher = AESGCM(key)

    def read(self) -> tuple[list[AIMessage], PhotoTarget | None]:
        if not self.path.exists():
            return [], None
        with self.path.open("rb") as saved:
            blob = saved.read(_LIMIT + 1)
        if len(blob) > _LIMIT or not blob.startswith(self._scope):
            raise ValueError("Invalid private history")
        start = len(self._scope)
        end = start + _NONCE
        payload = self._cipher.decrypt(blob[start:end], blob[end:], self._scope)
        turns, target = _FORMAT.validate_json(payload, strict=True)
        photos = sum(url is not None for _, _, url in turns)
        if (
            len(turns) > EXCHANGES
            or photos > OWNER_PHOTOS
            or (photos and not self._photos)
            or bool(photos) != bool(target)
        ):
            raise ValueError("Invalid private history")
        history: list[AIMessage] = []
        for text, reply, url in turns:
            question = AIMessage(role="user", content=text)
            if url is not None:
                image = ImageAttachment.restore({"name": "photo.jpg", "data_url": url})
                question = AIMessage(
                    role="user",
                    content=[
                        AITextPart(text=text),
                        AIImagePart(url=url, mime_type=image.mime_type),
                    ],
                )
            history.extend((question, AIMessage(role="assistant", content=reply)))
        return history, target

    def _encode(self, history: Sequence[AIMessage], target: PhotoTarget | None) -> bytes:
        # Only save delivered pairs, never model metadata, raw audio, transport
        # addresses, tool requests, system prompts or pending actions.
        turns: list[_Turn] = []
        for question, reply in zip(history[::2], history[1::2], strict=True):
            if (
                question.role != "user"
                or reply.role != "assistant"
                or not isinstance(reply.content, str)
            ):
                raise ValueError("Invalid private exchange")
            parts = question.content
            if isinstance(parts, str):
                turns.append((parts, reply.content, None))
            elif (
                self._photos
                and len(parts) == 2
                and isinstance(parts[0], AITextPart)
                and isinstance(parts[1], AIImagePart)
                and parts[1].url
            ):
                turns.append((parts[0].text, reply.content, parts[1].url))
            else:
                raise ValueError("Unsupported private message")
        nonce = secrets.token_bytes(_NONCE)
        data = _FORMAT.dump_json((turns, target))
        blob = self._scope + nonce + self._cipher.encrypt(nonce, data, self._scope)
        if len(blob) > _LIMIT:
            raise ValueError("Private history too large")
        return blob

    async def save(
        self,
        history: Sequence[AIMessage],
        target: PhotoTarget | None,
        allowed: Callable[[], bool],
    ) -> None:
        blob = await asyncio.to_thread(self._encode, tuple(history), target)
        if not allowed():
            return
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete_on_close=False) as temp:
            temp.write(blob)
            temp.close()
            os.replace(temp.name, self.path)
