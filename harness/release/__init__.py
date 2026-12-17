"""Модель версий релиза: провайдеры файлов версии, автоопределение и объект `release`."""

from __future__ import annotations

from .config import RELEASE_PATH_PATTERN, VERSION_FILE_PATTERN, ReleaseConfig, parse_release
from .versions import (
    PROVIDERS,
    SEMVER_PATTERN,
    AmbiguousVersionFilesError,
    DivergentVersionsError,
    NoVersionFileError,
    ReleaseError,
    VersionFileError,
    VersionNotFoundError,
    VersionProvider,
    VersionResolution,
    detect_version_files,
    provider_for,
    resolve_version_files,
)

__all__ = [
    "PROVIDERS",
    "RELEASE_PATH_PATTERN",
    "SEMVER_PATTERN",
    "VERSION_FILE_PATTERN",
    "AmbiguousVersionFilesError",
    "DivergentVersionsError",
    "NoVersionFileError",
    "ReleaseConfig",
    "ReleaseError",
    "VersionFileError",
    "VersionNotFoundError",
    "VersionProvider",
    "VersionResolution",
    "detect_version_files",
    "parse_release",
    "provider_for",
    "resolve_version_files",
]
