"""Объект `release` в `.harness/project.json`: один разбор для health и оркестрации."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

RELEASE_PATH_PATTERN = (
    r"^(?!/)(?!.*[:\\])(?!.*(?:^|/)\.{1,2}(?:/|$))(?!.*//)(?!.*\/$).+$"
)
VERSION_FILE_PATTERN = (
    r"^(?!/)(?!.*[:\\])(?!.*(?:^|/)\.{1,2}(?:/|$))(?!.*//)(?:[^/\r\n]+/)*"
    r"(?:VERSION|pyproject\.toml|package\.json|Cargo\.toml|gradle\.properties|[^/\r\n]+\.csproj)$"
)
RELEASE_FIELDS = frozenset({"version_files", "changelog", "fragments_dir"})
PROJECT_CONFIG_REL = ".harness/project.json"
FALLBACK_PROJECT_CONFIG_REL = "docs/settings/project.json"


@dataclass(frozen=True)
class ReleaseConfig:
    """Release settings; `version_files=None` selects root auto-detection."""

    version_files: tuple[str, ...] | None = None
    changelog: str = "CHANGELOG.md"
    fragments_dir: str = "changelog.d"


def _path(release: dict[str, object], key: str, default: str) -> str:
    if key not in release:
        return default
    value = release[key]
    if not isinstance(value, str) or not re.fullmatch(RELEASE_PATH_PATTERN, value):
        raise ValueError(f"release.{key} must be a relative path")
    return value


def _version_files(release: dict[str, object]) -> tuple[str, ...] | None:
    if "version_files" not in release:
        return None
    value = release["version_files"]
    if not isinstance(value, list) or not value:
        raise ValueError("release.version_files must be a non-empty list")
    for index, item in enumerate(value):
        if not isinstance(item, str) or not re.fullmatch(VERSION_FILE_PATTERN, item):
            raise ValueError(
                f"release.version_files[{index}] must be a relative path to a supported version file"
            )
    if len(set(value)) != len(value):
        raise ValueError("release.version_files must not repeat a file")
    return tuple(value)


def parse_release(config: dict[str, object]) -> ReleaseConfig:
    """Parse the optional `release` object; raise `ValueError` with bounded field diagnostics."""
    if "release" not in config:
        return ReleaseConfig()
    release = config["release"]
    if not isinstance(release, dict):
        raise ValueError("release must be an object")
    if set(release) - RELEASE_FIELDS:
        raise ValueError(
            "release must contain only version_files, changelog and fragments_dir"
        )
    return ReleaseConfig(
        version_files=_version_files(release),
        changelog=_path(release, "changelog", ReleaseConfig.changelog),
        fragments_dir=_path(release, "fragments_dir", ReleaseConfig.fragments_dir),
    )


def _read_project_release(path: Path, label: str) -> tuple[dict[str, object], ReleaseConfig]:
    from .versions import ReleaseError

    try:
        raw = path.read_text(encoding="utf-8")
        data: object = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ReleaseError(f"{label}: cannot read: {exc}") from exc
    if not isinstance(data, dict):
        raise ReleaseError(f"{label}: must contain a JSON object")
    try:
        parsed = parse_release(data)
    except ValueError as exc:
        raise ReleaseError(f"{label}: {exc}") from exc
    return data, parsed


def load_release_config(repo: Path) -> ReleaseConfig:
    """Load `release` from `.harness/project.json`, falling back to `docs/settings/project.json`.

    Read, JSON, and schema errors in whichever file is consulted fail closed with `ReleaseError`.
    Explicit `changelog` and `fragments_dir` keys in `.harness/project.json` override the
    fallback when `version_files` is omitted from `.harness/project.json`.
    """
    primary_path = repo / PROJECT_CONFIG_REL
    primary_data: dict[str, object] | None = None
    primary = ReleaseConfig()
    if primary_path.is_file():
        primary_data, primary = _read_project_release(primary_path, PROJECT_CONFIG_REL)
        if primary.version_files is not None:
            return primary

    fallback_path = repo / FALLBACK_PROJECT_CONFIG_REL
    if not fallback_path.is_file():
        return primary
    _, fallback = _read_project_release(fallback_path, FALLBACK_PROJECT_CONFIG_REL)
    raw_release = primary_data.get("release") if primary_data is not None else None
    explicit_keys = set(raw_release) if isinstance(raw_release, dict) else set()
    return ReleaseConfig(
        version_files=fallback.version_files,
        changelog=primary.changelog if "changelog" in explicit_keys else fallback.changelog,
        fragments_dir=(
            primary.fragments_dir if "fragments_dir" in explicit_keys else fallback.fragments_dir
        ),
    )
