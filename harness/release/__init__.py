"""Модель версий релиза: провайдеры файлов версии, автоопределение и объект `release`."""

from __future__ import annotations

from .changelog import (
    KEEP_A_CHANGELOG,
    AssembledRelease,
    ChangelogFormat,
    KeepAChangelog,
    assemble_release,
)
from .config import (
    RELEASE_PATH_PATTERN,
    VERSION_FILE_PATTERN,
    ReleaseConfig,
    parse_release,
)
from .fragments import (
    BUMPS,
    CATEGORIES,
    Fragment,
    FragmentError,
    NoFragmentsError,
    next_version,
    parse_fragment,
    read_fragments,
    validate_fragment,
    write_fragment,
)
from .pull_request import ChangedFile, check_pull_request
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
    "BUMPS",
    "CATEGORIES",
    "KEEP_A_CHANGELOG",
    "PROVIDERS",
    "RELEASE_PATH_PATTERN",
    "SEMVER_PATTERN",
    "VERSION_FILE_PATTERN",
    "AmbiguousVersionFilesError",
    "AssembledRelease",
    "ChangedFile",
    "ChangelogFormat",
    "DivergentVersionsError",
    "Fragment",
    "FragmentError",
    "KeepAChangelog",
    "NoFragmentsError",
    "NoVersionFileError",
    "ReleaseConfig",
    "ReleaseError",
    "VersionFileError",
    "VersionNotFoundError",
    "VersionProvider",
    "VersionResolution",
    "assemble_release",
    "check_pull_request",
    "detect_version_files",
    "next_version",
    "parse_fragment",
    "parse_release",
    "provider_for",
    "read_fragments",
    "resolve_version_files",
    "validate_fragment",
    "write_fragment",
]
