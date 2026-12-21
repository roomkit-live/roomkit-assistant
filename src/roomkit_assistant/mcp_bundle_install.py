"""Inspect a local MCPB without launching it. Publish only a complete extraction."""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import stat
import tempfile
import unicodedata
import uuid
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from roomkit_assistant.mcp_bundle import (
    MAX_MANIFEST,
    BundleError,
    Manifest,
    bundle_dir,
    relative_name,
    required_files,
)

MAX_ARCHIVE = 256 * 1024 * 1024
_MAX_CONTENTS = 512 * 1024 * 1024
_MAX_ENTRIES = 30000
_ARCHIVE_ERRORS = (OSError, zipfile.BadZipFile, UnicodeError, EOFError, zlib.error, RuntimeError)


@dataclass(frozen=True)
class Preview:
    manifest: Manifest
    digest: str
    manifest_digest: str
    # The user approves these exact bytes. Never reopen a possibly replaced download.
    archive: bytes = field(repr=False)


def _validate(archive: zipfile.ZipFile) -> set[str]:
    entries = archive.infolist()
    if len(entries) > _MAX_ENTRIES or sum(i.file_size for i in entries) > _MAX_CONTENTS:
        raise BundleError("The bundle exceeds the 30,000 entry or 512 MB extraction limit.")
    paths = set()
    files = set()
    for entry in entries:
        if entry.orig_filename != entry.filename or entry.flag_bits & 1:
            raise BundleError("Invalid or encrypted bundle entry.")
        if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise BundleError("Unsupported ZIP compression.")
        kind = stat.S_IFMT(entry.external_attr >> 16)
        if kind and kind != (stat.S_IFDIR if entry.is_dir() else stat.S_IFREG):
            raise BundleError("Bundles cannot contain links or special files.")
        name = relative_name(entry.filename.removesuffix("/"))
        key = unicodedata.normalize("NFC", name).casefold()
        if key in paths:
            raise BundleError("The bundle contains duplicate file names.")
        paths.add(key)
        if not entry.is_dir():
            files.add(name)
    return files


def inspect_bundle(path: Path) -> Preview:
    if path.suffix.lower() != ".mcpb" or not path.is_file():
        raise BundleError("Choose a local .mcpb file.")
    try:
        with path.open("rb") as source:
            if os.fstat(source.fileno()).st_size > MAX_ARCHIVE:
                raise BundleError("The bundle exceeds the 256 MB download limit.")
            data = source.read(MAX_ARCHIVE + 1)
    except OSError as exc:
        raise BundleError("Cannot read this MCP bundle. Check the file and try again.") from exc
    return inspect_bytes(data)


def inspect_bytes(data: bytes, *, expected_digest: str | None = None) -> Preview:
    """Verify a registry download before passing it to the same local bundle reader."""
    if len(data) > MAX_ARCHIVE:
        raise BundleError("The bundle exceeds the 256 MB download limit.")
    digest = hashlib.sha256(data).hexdigest()
    if expected_digest is not None and digest != expected_digest:
        raise BundleError("Bundle SHA-256 mismatch. The download was discarded.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            files = _validate(archive)
            if (
                "manifest.json" not in files
                or archive.getinfo("manifest.json").file_size > MAX_MANIFEST
            ):
                raise BundleError("Expected a manifest.json up to 256 KB at the bundle root.")
            raw = archive.read("manifest.json")
            manifest = Manifest.parse(raw)
            if missing := required_files(manifest) - files:
                raise BundleError(f"The bundle is missing {sorted(missing)[0]}.")
            if manifest.kind == "uv" and any(
                name.casefold().startswith((".venv/", "server/venv/", "server/lib/"))
                for name in files
            ):
                raise BundleError("A uv bundle must not include an existing Python environment.")
        return Preview(manifest, digest, hashlib.sha256(raw).hexdigest(), data)
    except _ARCHIVE_ERRORS as exc:
        raise BundleError(
            "Cannot read this MCP bundle. Check the download and try again."
        ) from exc


@dataclass
class StagedBundle:
    server: dict[str, Any]
    temporary: tempfile.TemporaryDirectory[str]

    def publish(self) -> dict[str, Any]:
        """On the UI thread, only if the preview is still open."""
        destination = bundle_dir(self.server["id"])
        try:
            if destination.exists() or destination.is_symlink():
                raise BundleError("This installation ID is already in use.")
            (Path(self.temporary.name) / "package").rename(destination)
            return self.server
        except OSError as exc:
            raise BundleError("Could not finish installing the bundle.") from exc
        finally:
            self.temporary.cleanup()


def _is_executable(manifest: Manifest, entry: zipfile.ZipInfo) -> bool:
    if manifest.kind != "binary":
        return False
    if entry.filename == manifest.command:
        return True
    # A launcher can select a bundled helper by CPU. Honor only the Unix
    # owner-execute flag, never copy the full mode from the archive.
    return (
        os.name == "posix"
        and entry.create_system == 3  # Unix
        and bool((entry.external_attr >> 16) & stat.S_IXUSR)
    )


def stage_bundle(preview: Preview) -> StagedBundle:
    """Unpack into a private sibling. No install scripts, interpreters or shell."""
    manifest = preview.manifest
    server_id = uuid.uuid4().hex
    parent = bundle_dir(server_id).parent
    if parent.is_symlink():
        raise BundleError("Invalid bundle storage directory.")
    try:
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=parent)
    except OSError as exc:
        raise BundleError("Cannot create the bundle storage directory.") from exc
    try:
        root = Path(temporary.name) / "package"
        root.mkdir(mode=0o700)
        with zipfile.ZipFile(io.BytesIO(preview.archive)) as archive:
            for entry in archive.infolist():
                destination = root / relative_name(entry.filename.removesuffix("/"))
                if entry.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, destination.open("xb") as output:
                    shutil.copyfileobj(source, output)
                if _is_executable(manifest, entry):
                    destination.chmod(0o700)
    except _ARCHIVE_ERRORS as exc:
        temporary.cleanup()
        raise BundleError(
            "Could not unpack the bundle. Check the file and available space."
        ) from exc
    server = {
        "id": server_id,
        "name": manifest.name,
        "transport": "stdio",
        "enabled": False,
        "skills": False,
        "instructions": False,
        "bundle": {
            "name": manifest.name,
            "version": manifest.version,
            "type": manifest.kind,
            "sha256": preview.digest,
            "manifest_sha256": preview.manifest_digest,
        },
    }
    return StagedBundle(server, temporary)


def uninstall_bundle(server: dict[str, Any]) -> None:
    """Only remove this server's managed copy, never the user's original file."""
    if "bundle" not in server:
        return
    root = bundle_dir(str(server.get("id", "")))
    if root.is_symlink() or root.parent.is_symlink():
        raise BundleError("Invalid bundle directory. No files were removed.")
    try:
        if root.exists():
            shutil.rmtree(root)
    except OSError as exc:
        raise BundleError(
            "Cannot remove this bundle. Close active sessions and try again."
        ) from exc
