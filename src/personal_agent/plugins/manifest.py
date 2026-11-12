"""Strict, inert plugin manifests. Permission requests never grant authority."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Mapping

MAX_MANIFEST_BYTES = 65_536
NAME = re.compile(r"[a-z][a-z0-9]*(?:[.-][a-z0-9]+)*", re.ASCII)
ENTRY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*:[A-Za-z_][A-Za-z0-9_]*", re.ASCII)
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", re.ASCII)
CLAUSE = re.compile(r"(>=|<=|==|>|<)\s*(\S+)", re.ASCII)


class ManifestError(ValueError):
    pass


def _version(value: Any) -> tuple[int, int, int]:
    if not isinstance(value, str) or not VERSION.fullmatch(value) or len(value) > 64:
        raise ManifestError("Expected stable version MAJOR.MINOR.PATCH")
    return tuple(int(part) for part in value.split("."))


def _clauses(value: Any) -> tuple[tuple[str, tuple[int, int, int]], ...]:
    if not isinstance(value, str) or not value or len(value) > 256:
        raise ManifestError("Invalid version constraint")
    result = []
    for clause in value.split(","):
        match = CLAUSE.fullmatch(clause.strip())
        if match is None:
            raise ManifestError("Use comma-separated comparisons, e.g. >=0.1.0,<0.2.0")
        result.append((match[1], _version(match[2])))
    return tuple(result)


def satisfies(version: str, constraint: str) -> bool:
    current = _version(version)
    for operator, bound in _clauses(constraint):
        comparisons = {
            ">=": current >= bound, "<=": current <= bound, "==": current == bound,
            ">": current > bound, "<": current < bound,
        }
        if not comparisons[operator]:
            return False
    return True


def _object(value: Any, keys: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise ManifestError(f"{label}: required fields are {', '.join(sorted(keys))}; unknown fields rejected")
    return value


def _name(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 128 or not NAME.fullmatch(value):
        raise ManifestError("Invalid plugin or permission name")
    return value


@dataclass(frozen=True)
class Dependency:
    id: str
    version: str


@dataclass(frozen=True)
class PluginManifest:
    schema_version: int
    id: str
    version: str
    entrypoint: str
    execution: str
    harness: str
    python: str
    dependencies: tuple[Dependency, ...]
    requested_permissions: tuple[str, ...]

    @classmethod
    def from_dict(cls, raw: Any) -> PluginManifest:
        data = _object(raw, {
            "schema_version", "id", "version", "entrypoint", "execution",
            "compatibility", "dependencies", "requested_permissions",
        }, "manifest")
        if type(data["schema_version"]) is not int or data["schema_version"] != 1:
            raise ManifestError("Unsupported schema_version")
        plugin_id = _name(data["id"])
        _version(data["version"])
        entrypoint = data["entrypoint"]
        if not isinstance(entrypoint, str) or len(entrypoint) > 256 or not ENTRY.fullmatch(entrypoint):
            raise ManifestError("entrypoint must be module.path:factory; paths and commands are rejected")
        if data["execution"] not in ("inprocess", "worker"):
            raise ManifestError("execution must be inprocess or worker")
        compatibility = _object(data["compatibility"], {"harness", "python"}, "compatibility")
        _clauses(compatibility["harness"])
        _clauses(compatibility["python"])
        dependencies = data["dependencies"]
        if not isinstance(dependencies, dict) or len(dependencies) > 128:
            raise ManifestError("dependencies must be an object with at most 128 entries")
        parsed_dependencies = []
        for name, constraint in dependencies.items():
            _name(name)
            if name == plugin_id:
                raise ManifestError("A plugin cannot depend on itself")
            _clauses(constraint)
            parsed_dependencies.append(Dependency(name, constraint))
        permissions = data["requested_permissions"]
        if not isinstance(permissions, list) or len(permissions) > 128:
            raise ManifestError("requested_permissions must be an array with at most 128 entries")
        for permission in permissions:
            _name(permission)
        if len(set(permissions)) != len(permissions):
            raise ManifestError("Duplicate permission request")
        return cls(
            schema_version=1, id=plugin_id, version=data["version"], entrypoint=entrypoint,
            execution=data["execution"], harness=compatibility["harness"],
            python=compatibility["python"], dependencies=tuple(sorted(parsed_dependencies, key=lambda d: d.id)),
            requested_permissions=tuple(permissions),
        )

    def check_compatibility(
        self, harness_version: str, python_version: str,
        installed_plugins: Mapping[str, str] | None = None,
    ) -> None:
        if not satisfies(harness_version, self.harness):
            raise ManifestError("Incompatible harness version")
        if not satisfies(python_version, self.python):
            raise ManifestError("Incompatible Python version")
        installed = installed_plugins or {}
        for dependency in self.dependencies:
            if dependency.id not in installed:
                raise ManifestError(f"Missing dependency: {dependency.id}")
            if not satisfies(installed[dependency.id], dependency.version):
                raise ManifestError(f"Incompatible dependency: {dependency.id}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version, "id": self.id, "version": self.version,
            "entrypoint": self.entrypoint, "execution": self.execution,
            "compatibility": {"harness": self.harness, "python": self.python},
            "dependencies": {dependency.id: dependency.version for dependency in self.dependencies},
            "requested_permissions": list(self.requested_permissions),
        }


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ManifestError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ManifestError("Non-standard JSON constants are not accepted")


def load_manifest(path: str | Path) -> PluginManifest:
    try:
        with Path(path).open("rb") as stream:
            payload = stream.read(MAX_MANIFEST_BYTES + 1)
        if len(payload) > MAX_MANIFEST_BYTES:
            raise ManifestError("Manifest exceeds 64 KiB")
        raw = json.loads(
            payload.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ManifestError(f"Cannot read manifest: {type(error).__name__}") from None
    return PluginManifest.from_dict(raw)
