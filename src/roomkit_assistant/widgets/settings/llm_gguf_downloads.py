"""Coordinate GGUF transfers that may share the same cache files."""

from __future__ import annotations

import asyncio
import contextlib
import threading

from roomkit_assistant import gguf_models as hub
from roomkit_assistant.widgets.settings.model_library import Progress


def model_id(reference: str) -> str:
    """A GGUF download's ID in ``model_jobs``."""
    return f"gguf:{reference}"


async def download_gguf(repo: str, quant: str, token: str, progress: Progress) -> None:
    """Read *repo* again (its commit, each file's SHA-256), then download
    *quant* on a worker thread.  Cancelling stops it between chunks; what
    arrived stays for the next try."""
    info = await hub.HubClient(token).repo(repo)
    file = info.quant(quant)
    if file is None:
        raise hub.HubError(f"{repo} no longer offers {quant}.")
    await download_file(file, info.commit, token, progress)


# Both a recommendation and a search result may point to the same partial file.
# All mutations run on the Qt event loop, including cancellation cleanup.
_downloading: set[tuple[str, str]] = set()


def transferring(model: hub.CachedModel) -> bool:
    return any(
        (model.repo.casefold(), path.resolve().name) in _downloading for path in model.files
    )


async def download_file(file: hub.GGUFFile, commit: str, token: str, progress: Progress) -> None:
    parts = {(file.repo.casefold(), part.sha256) for part in file.parts}
    if _downloading & parts:
        raise hub.HubError("This file is already being downloaded. See Downloads.")
    _downloading.update(parts)
    try:
        await _write_file(file, commit, token, progress)
    finally:
        _downloading.difference_update(parts)


async def _write_file(file: hub.GGUFFile, commit: str, token: str, progress: Progress) -> None:
    cancelled = threading.Event()
    job = asyncio.ensure_future(
        asyncio.to_thread(
            hub.download,
            file,
            commit,
            token=token,
            progress=progress,
            cancelled=cancelled,
        )
    )
    try:
        await asyncio.shield(job)
    except asyncio.CancelledError:
        cancelled.set()
        with contextlib.suppress(Exception):
            await job
        raise
