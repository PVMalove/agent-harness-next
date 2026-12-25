"""Объект `release` в `.harness/project.json`: один разбор для health и оркестрации."""

from __future__ import annotations

import re
from dataclasses import dataclass

RELEASE_PATH_PATTERN = (
    r"^(?!/)(?!.*[:\\])(?!.*(?:^|/)\.{1,2}(?:/|$))(?!.*//)(?!.*\/$).+$"
)
VERSION_FILE_PATTERN = (
    r"^(?!/)(?!.*[:\\])(?!.*(?:^|/)\.{1,2}(?:/|$))(?!.*//)(?:[^/\r\n]+/)*"
    r"(?:VERSION|pyproject\.toml|package\.json|Cargo\.toml|gradle\.properties|[^/\r\n]+\.csproj)$"
)
RELEASE_FIELDS = frozenset({"version_files", "changelog", "fragments_dir"})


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
