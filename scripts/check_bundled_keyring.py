"""Check the frozen app's keyring without opening the user's credential store."""

import sys
from importlib.metadata import distributions
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader


def main() -> None:
    name = "roomkit assistant"
    if sys.platform == "darwin":
        root = Path("dist", f"{name}.app", "Contents")
        executable, data = root / "MacOS" / name, root / "Resources"
        backend = "keyring.backends.macOS"
    else:
        root = Path("dist", name)
        executable, data = root / name, root / "_internal"
        backend = "keyring.backends.SecretService"
        if sys.platform == "win32":
            executable = executable.with_suffix(".exe")
            backend = "keyring.backends.Windows"

    archive = CArchiveReader(str(executable)).open_embedded_archive("PYZ.pyz")
    if "keyring" not in archive.toc or backend not in archive.toc:
        raise SystemExit(f"Missing keyring or {backend} in {executable}")
    # keyring discovers the bundled backends through distribution metadata.
    for dist in distributions(name="keyring", path=[str(data)]):
        if any(ep.module == backend for ep in dist.entry_points.select(group="keyring.backends")):
            return
    raise SystemExit(f"Missing keyring entry point for {backend} in {data}")


if __name__ == "__main__":
    main()
