"""Local MCP bundle manifests. Resolve structured stdio arguments only at launch."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from roomkit_assistant.cli_exec import search_path
from roomkit_assistant.env_config import parse_env_block
from roomkit_assistant.paths import data_dir

MAX_MANIFEST = 256 * 1024
_VARIABLE = re.compile(r"\$\{([^{}]+)\}")
_TYPES = {"uv": "uv", "python": "Python", "node": "Node.js", "binary": "Native executable"}


class BundleError(ValueError):
    """A problem safe to show in Settings. Keep field values out of errors."""


def _check(condition: object, message: str) -> None:
    if not condition:
        raise BundleError(message)


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise BundleError("Expected an object in manifest.json.")
    return value


def _text(value: Any, *, required: bool = False, limit: int = 4096) -> str:
    if not isinstance(value, str) or len(value) > limit or "\0" in value:
        raise BundleError("Invalid text in manifest.json.")
    if required and not value.strip():
        raise BundleError("The bundle is missing a required manifest field.")
    return value


def relative_name(name: str) -> str:
    """Only portable, relative paths inside the bundle, including on Windows."""
    for part in name.split("/"):
        if (
            not part
            or part in (".", "..")
            or part.endswith((" ", "."))
            or any(c in part for c in "\\:\0")
            or re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", part)
        ):
            raise BundleError("The bundle contains an unsafe path.")
    return name


def bundle_dir(server_id: str) -> Path:
    _check(re.fullmatch("[0-9a-f]{32}", server_id), "Invalid bundle installation ID.")
    return data_dir() / "mcp-bundles" / server_id


def _variables(root: Path) -> dict[str, str]:
    home = Path.home()
    return {
        "__dirname": str(root),
        "HOME": str(home),
        "DESKTOP": str(home / "Desktop"),
        "DOCUMENTS": str(home / "Documents"),
        "DOWNLOADS": str(home / "Downloads"),
        "pathSeparator": os.sep,
        "/": os.sep,
    }


@dataclass(frozen=True)
class Field:
    key: str
    kind: str
    title: str
    hint: str
    required: bool
    sensitive: bool
    multiple: bool
    default: str
    minimum: float
    maximum: float

    @property
    def storage_key(self) -> str:
        # Reuse the server's secret store even for an innocuously named field.
        return ("MCPB_SECRET_" if self.sensitive else "MCPB_VALUE_") + self.key

    @classmethod
    def parse(cls, key: str, spec: dict[str, Any]) -> Field:
        _check(re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", key), "Invalid bundle setting name.")
        kind = _text(spec.get("type"))
        _check(
            kind in ("string", "number", "file", "directory", "boolean"),
            "Unsupported type of bundle setting.",
        )
        for flag in ("required", "sensitive", "multiple"):
            _check(isinstance(spec.get(flag, False), bool), "Invalid bundle setting flag.")
        multiple = spec.get("multiple", False)
        sensitive = spec.get("sensitive", False)
        _check(not multiple or kind in ("file", "directory"), "Unsupported multiple values.")
        _check(not sensitive or kind == "string", "Only text settings may be sensitive.")
        default = spec.get("default", False if kind == "boolean" else "")
        if multiple and isinstance(default, list):
            default = "\n".join(_text(x) for x in default)
        elif isinstance(default, (bool, float, int)):
            default = json.dumps(default)
        default = _text(default)
        if sensitive:
            default = ""
        limits = (spec.get("min", -math.inf), spec.get("max", math.inf))
        _check(
            all(isinstance(n, (float, int)) for n in limits) and limits[0] <= limits[1],
            "Invalid numeric limits.",
        )
        return cls(
            key,
            kind,
            _text(spec.get("title", key), limit=160),
            _text(spec.get("description", ""), limit=2048),
            spec.get("required", False),
            sensitive,
            multiple,
            default,
            *limits,
        )

    def validate(self, value: str) -> None:
        _check(value or not self.required, f"Enter a value for {self.title}.")
        _check(
            "\0" not in value and (self.multiple or len(value.splitlines()) <= 1),
            f"Invalid value for {self.title}.",
        )
        if self.kind == "boolean":
            _check(value in ("true", "false"), f"Check {self.title}.")
        if value and self.kind == "number":
            try:
                number = float(value)
            except (ValueError, OverflowError):
                number = math.nan
            _check(
                math.isfinite(number) and self.minimum <= number <= self.maximum,
                f"Enter a valid number for {self.title}.",
            )


@dataclass(frozen=True)
class Manifest:
    name: str
    version: str
    author: str
    description: str
    kind: str
    entry: str
    command: str
    args: list[str]
    env: dict[str, str]
    fields: list[Field]
    runtimes: dict[str, str]

    @property
    def runtime_label(self) -> str:
        requirements = [f"{_TYPES.get(k, k)} {v}" for k, v in self.runtimes.items()]
        if self.kind not in self.runtimes:
            requirements.insert(0, _TYPES[self.kind])
        return " · ".join(requirements)

    @classmethod
    def parse(cls, raw: bytes) -> Manifest:
        _check(len(raw) <= MAX_MANIFEST, "The bundle manifest is too large.")
        try:
            data = _object(json.loads(raw.decode("utf-8-sig")))
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise BundleError("Cannot read manifest.json as JSON.") from exc
        spec = data.get("manifest_version")
        _check(spec in ("0.1", "0.2", "0.3", "0.4"), "Unsupported MCPB manifest version.")
        compatibility = _object(data.get("compatibility", {}))
        platforms = compatibility.get("platforms", [sys.platform])
        _check(
            isinstance(platforms, list) and sys.platform in platforms,
            "This bundle does not support this operating system.",
        )
        runtimes = _object(compatibility.get("runtimes", {}))
        server = _object(data.get("server"))
        kind = _text(server.get("type"))
        _check(
            kind in _TYPES and (kind != "uv" or spec == "0.4"),
            "Unsupported MCPB server type or version.",
        )
        entry = relative_name(_text(server.get("entry_point"), required=True).removeprefix("./"))
        config = _object(server.get("mcp_config", {}))
        overrides = _object(config.get("platform_overrides", {}))
        override = _object(overrides.get(sys.platform, {}))
        env = {**_object(config.get("env", {})), **_object(override.get("env", {}))}
        config = {**config, **override}
        _check(
            all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k) for k in env),
            "Invalid environment variable name.",
        )
        command = _text(config.get("command", entry if kind == "binary" else kind))
        if kind == "binary":
            command = command.removeprefix("${__dirname}/").removeprefix("./")
            if sys.platform == "win32":
                if not command.lower().endswith(".exe"):
                    command += ".exe"
                if not entry.lower().endswith(".exe"):
                    entry += ".exe"
            relative_name(command)
        else:
            allowed = ("python", "python3") if kind == "python" else (kind,)
            _check(
                command.removesuffix(".exe") in allowed,
                "The launch command does not match the bundle runtime.",
            )
        default_args = [] if kind == "binary" else ["${__dirname}/" + entry]
        if kind == "uv":
            default_args.insert(0, "run")
        args = config.get("args", default_args)
        _check(isinstance(args, list) and len(args) <= 1024, "Invalid bundle arguments.")
        _check(kind != "uv" or args[:1] == ["run"], "Only uv run bundles are supported.")
        fields = [
            Field.parse(k, _object(v)) for k, v in _object(data.get("user_config", {})).items()
        ]
        _check(len(fields) <= 64, "Too many bundle settings.")
        manifest = cls(
            _text(data.get("name"), required=True, limit=160),
            _text(data.get("version"), required=True, limit=80),
            _text(_object(data.get("author")).get("name"), required=True, limit=160),
            _text(data.get("long_description") or data.get("description", ""), limit=32768),
            kind,
            entry,
            command,
            [_text(a) for a in args],
            {k: _text(v) for k, v in env.items()},
            fields,
            {k: _text(v, limit=100) for k, v in runtimes.items()},
        )
        # Check templates without ever substituting real credentials into command arguments.
        variables = set(_variables(Path())) | {"user_config." + f.key for f in fields}
        secrets = {"user_config." + f.key for f in fields if f.sensitive}
        for template in [*manifest.args, *manifest.env.values()]:
            _check(set(_VARIABLE.findall(template)) <= variables, "Unknown bundle variable.")
        for arg in manifest.args:
            _check(
                not secrets.intersection(_VARIABLE.findall(arg)),
                "Sensitive settings must be passed through the environment.",
            )
        return manifest

    def runtime(self, root: Path) -> str:
        if self.kind == "binary":
            return str(root / self.command)
        names = [self.command]
        if self.kind == "python" and self.command == "python":
            names = ["python3", "python"]
        for name in names:
            if path := shutil.which(name, path=search_path()):
                return os.path.abspath(path)
        raise BundleError(f"Install {_TYPES[self.kind]} to enable this bundle.")

    def values(self, server: dict[str, Any]) -> dict[str, str]:
        saved = parse_env_block(server.get("env", ""))
        variables = _variables(bundle_dir(server["id"]))
        result = {}
        for field in self.fields:
            value = saved.get(field.storage_key)
            if value is None:
                value = _VARIABLE.sub(lambda m: variables.get(m[1], m[0]), field.default)
            elif field.multiple and value:
                try:
                    paths = json.loads(value)
                    _check(isinstance(paths, list), "Invalid saved paths.")
                    value = "\n".join(_text(p) for p in paths)
                except ValueError as exc:
                    raise BundleError("Invalid saved paths.") from exc
            result[field.key] = value
        return result

    def encode(self, values: dict[str, str]) -> str:
        lines = []
        for field in self.fields:
            value = values[field.key].strip()
            if field.multiple:
                value = json.dumps(value.splitlines())
            elif len(value.splitlines()) > 1:
                raise BundleError("Each text setting must fit on one line.")
            lines.append(f"{field.storage_key}={value}")
        return "\n".join(lines)

    def launch(self, server: dict[str, Any]) -> tuple[str, list[str], dict[str, str], Path]:
        root = bundle_dir(server["id"])
        variables = _variables(root)
        values = self.values(server)
        multiple = set()
        for field in self.fields:
            value = values[field.key]
            field.validate(value)
            key = "user_config." + field.key
            variables[key] = value
            if field.multiple:
                multiple.add(key)

        def expand(template: str) -> str:
            return _VARIABLE.sub(lambda m: variables[m[1]], template)

        args = []
        for arg in self.args:
            match = _VARIABLE.fullmatch(arg)
            if match and match[1] in multiple:
                args.extend(variables[match[1]].splitlines())
            else:
                args.append(expand(arg))
        env = {"PATH": search_path()}
        if self.kind == "python" and (root / "server/lib").is_dir():
            env["PYTHONPATH"] = str(root / "server/lib")
        env.update({k: expand(v) for k, v in self.env.items()})
        return self.runtime(root), args, env, root


def installed_manifest(server: dict[str, Any]) -> Manifest:
    info = _object(server.get("bundle"))
    root = bundle_dir(_text(server.get("id")))
    try:
        path = root / "manifest.json"
        _check(
            not root.parent.is_symlink()
            and not root.is_symlink()
            and not path.is_symlink()
            and path.is_file(),
            "Cannot read this bundle. Reinstall it or remove the server.",
        )
        with path.open("rb") as stream:
            raw = stream.read(MAX_MANIFEST + 1)
        _check(
            hashlib.sha256(raw).hexdigest() == info.get("manifest_sha256"),
            "The installed manifest changed. Reinstall this bundle.",
        )
        manifest = Manifest.parse(raw)
        for item in required_files(manifest):
            file = root / item
            _check(
                file.is_file() and file.resolve().is_relative_to(root.resolve()),
                "Bundle files are missing. Reinstall this bundle.",
            )
        return manifest
    except (OSError, RuntimeError) as exc:
        raise BundleError("Cannot read this bundle. Reinstall it or remove the server.") from exc


def required_files(manifest: Manifest) -> set[str]:
    files = {"manifest.json", manifest.entry}
    if manifest.kind == "binary":
        files.add(manifest.command)
    if manifest.kind == "uv":
        files.add("pyproject.toml")
    return files
