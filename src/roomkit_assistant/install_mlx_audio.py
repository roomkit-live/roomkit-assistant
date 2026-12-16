"""Standalone installer run only when the MLX Audio component is explicitly requested."""

import subprocess
import sys
import venv
from pathlib import Path


def install(uv: str, root: Path, version: str) -> None:
    ready = root / ".ready"
    ready.unlink(missing_ok=True)
    venv.EnvBuilder(with_pip=False, symlinks=True).create(root)
    python = str(root / "bin" / "python")
    subprocess.run(
        [uv, "pip", "install", "--no-config", "--python", python, f"mlx-audio=={version}"],
        check=True,
    )
    subprocess.run([python, "-I", "-c", "from mlx_audio.stt import load"], check=True)
    ready.touch()


if __name__ == "__main__":
    install(sys.argv[1], Path(sys.argv[2]), sys.argv[3])
