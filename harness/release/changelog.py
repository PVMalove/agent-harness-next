"""Сборка секции релиза в changelog из фрагментов через интерфейс формата changelog."""

from __future__ import annotations

import datetime
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .config import ReleaseConfig
from .fragments import (
    CATEGORIES,
    Fragment,
    NoFragmentsError,
    next_version,
    read_fragments,
)
from .versions import ReleaseError, resolve_version_files


class ChangelogFormat(Protocol):
    """Builds the new full changelog text with a section for `version`."""

    def assemble(
        self,
        changelog: str,
        version: str,
        date: datetime.date,
        fragments: Sequence[Fragment],
    ) -> str: ...


class KeepAChangelog:
    """Keep a Changelog: `## [X.Y.Z] - YYYY-MM-DD` above the previous releases."""

    def assemble(
        self,
        changelog: str,
        version: str,
        date: datetime.date,
        fragments: Sequence[Fragment],
    ) -> str:
        lines = changelog.splitlines(keepends=True)
        if any(line.startswith(f"## [{version}]") for line in lines):
            raise ReleaseError(f"changelog already has a [{version}] section")
        blocks = [f"## [{version}] - {date.isoformat()}\n"]
        for category in CATEGORIES:
            entries = [
                fragment for fragment in fragments if fragment.category == category
            ]
            if entries:
                ordered = sorted(entries, key=lambda fragment: fragment.issue)
                blocks.append(f"### {category}\n")
                blocks.append("".join(f"{fragment.text}\n" for fragment in ordered))
        section = "\n".join(blocks)
        index = next(
            (number for number, line in enumerate(lines) if line.startswith("## ")),
            None,
        )
        if index is None:
            return changelog.rstrip("\n") + "\n\n" + section
        return "".join(lines[:index]) + section + "\n" + "".join(lines[index:])


KEEP_A_CHANGELOG = KeepAChangelog()


@dataclass(frozen=True)
class AssembledRelease:
    """Release version and the removed fragment paths relative to the repository."""

    version: str
    removed: tuple[str, ...]


def assemble_release(
    repo: Path,
    config: ReleaseConfig,
    date: datetime.date,
    changelog_format: ChangelogFormat = KEEP_A_CHANGELOG,
) -> AssembledRelease:
    """Write the release section from the fragments, then delete them; version files stay unchanged."""
    found = read_fragments(repo / config.fragments_dir)
    if not found:
        raise NoFragmentsError(
            f"{config.fragments_dir}: no changelog fragments to assemble"
        )
    current = resolve_version_files(repo, config).version
    version = next_version(current, (fragment.bump for _, fragment in found))
    changelog_path = repo / config.changelog
    if not changelog_path.is_file():
        raise ReleaseError(f"{config.changelog}: changelog does not exist")
    text = changelog_path.read_bytes().decode("utf-8")
    updated = changelog_format.assemble(
        text, version, date, [fragment for _, fragment in found]
    )
    changelog_path.write_bytes(updated.encode("utf-8"))
    removed: list[str] = []
    for path, _ in found:
        path.unlink()
        removed.append(f"{config.fragments_dir}/{path.name}")
    return AssembledRelease(version=version, removed=tuple(removed))
