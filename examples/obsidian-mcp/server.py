"""An optional local stdio server for a single Obsidian vault."""

import json
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)


def server(vault: Path) -> MCPServer:
    vault = vault.resolve(strict=True)
    binary = shutil.which("obsidian")
    if not binary or not (vault / ".obsidian").is_dir():
        raise ValueError("Select a vault and enable the Obsidian CLI.")

    def invoke(*arguments: str) -> str:
        proc = subprocess.run(
            [binary, f"vault={vault.name}", *arguments],
            cwd=vault,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=20,
            check=True,
        )
        if proc.stdout.startswith(("Error:", "Vault not found.")):
            raise ValueError("Obsidian could not complete this request.")
        return proc.stdout.strip()

    def check_vault() -> None:
        # The CLI can fall back to the active vault if the configured one closes.
        path = invoke("vault", "info=path")
        if not path or Path(path).resolve(strict=True) != vault:
            raise ValueError("Open the selected vault in Obsidian.")

    def notes() -> list[str]:
        check_vault()
        paths = []
        for name in invoke("files", "ext=md").splitlines():
            path = vault / name
            if (
                not Path(name).is_absolute()
                and name.lower().endswith(".md")
                and not any(part.startswith(".") for part in Path(name).parts)
                and path.resolve() == path
                and path.is_relative_to(vault)
                and path.is_file()
            ):
                paths.append(name)
        return paths

    app = MCPServer("Obsidian vault")

    @app.tool(annotations=READ)
    def obsidian_list_notes() -> list[str]:
        """List Markdown note paths in the configured vault."""
        return notes()

    @app.tool(annotations=READ)
    def obsidian_read_note(path: str) -> str:
        """Read a specific Markdown note by its exact vault-relative path."""
        if path not in notes():
            raise ValueError("Choose a listed note.")
        return invoke("read", f"path={path}")

    @app.tool(annotations=READ)
    def obsidian_open_tasks() -> list[dict]:
        """List unfinished tasks with their source note and line. Use once per report."""
        allowed = set(notes())
        tasks = json.loads(invoke("tasks", "todo", "format=json"))
        return [task for task in tasks if task.get("file") in allowed]

    @app.tool(
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
    )
    def obsidian_create_report(day: date, markdown: str) -> str:
        """Create a new Rapport YYYY-MM-DD.md at the vault root. Never replaces a note."""
        check_vault()
        if not markdown.strip():
            raise ValueError("The report is empty.")
        path = vault / f"Rapport {day.isoformat()}.md"
        # Exclusive creation also rejects a pre-existing symbolic link.
        with path.open("x", encoding="utf-8") as output:
            output.write(markdown.strip() + "\n")
        return path.name

    return app


if __name__ == "__main__":
    server(Path(sys.argv[1])).run("stdio")
