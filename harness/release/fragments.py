"""Фрагменты changelog: формат `changelog.d/<issue>.md`, запись, проверка и следующая версия.

Фрагмент начинается с front-matter из двух ключей `bump` и `category` между строками `---`,
за ним идёт текст записи changelog. Разбор строгий и не требует YAML: любое отклонение даёт
`FragmentError`, сообщение которой начинается с имени файла фрагмента.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .versions import SEMVER_PATTERN, ReleaseError

BUMPS = ("patch", "minor", "major")
CATEGORIES = (
    "Breaking Changes",
    "Added",
    "Changed",
    "Deprecated",
    "Removed",
    "Fixed",
    "Security",
)
FRAGMENT_NAME = re.compile(r"([1-9][0-9]*)\.md")
README = "README.md"
_FIELD = re.compile(r"(bump|category): (.+)")


class FragmentError(ReleaseError):
    """A changelog fragment is malformed; the message starts with the fragment file name."""


class NoFragmentsError(ReleaseError):
    """A release has no changelog fragments to assemble."""


@dataclass(frozen=True)
class Fragment:
    """One parsed changelog fragment."""

    issue: int
    bump: str
    category: str
    text: str


def _issue(name: str) -> int:
    match = FRAGMENT_NAME.fullmatch(Path(name).name)
    if not match:
        raise FragmentError(f"{name}: fragment name must be <issue>.md")
    return int(match.group(1))


def parse_fragment(text: str, name: str) -> Fragment:
    """Parse fragment `text`; `name` is the file name used for the issue number and in errors."""
    issue = _issue(name)
    lines = text.splitlines()
    if len(lines) < 4 or lines[0] != "---" or lines[3] != "---":
        raise FragmentError(
            f"{name}: front-matter must be '---', bump, category, '---'"
        )
    fields: dict[str, str] = {}
    for line in lines[1:3]:
        match = _FIELD.fullmatch(line)
        if not match or match.group(1) in fields:
            raise FragmentError(
                f"{name}: front-matter must hold exactly 'bump: ' and 'category: '"
            )
        fields[match.group(1)] = match.group(2).strip()
    if fields["bump"] not in BUMPS:
        raise FragmentError(
            f"{name}: unknown bump {fields['bump']!r}; expected one of {', '.join(BUMPS)}"
        )
    if fields["category"] not in CATEGORIES:
        raise FragmentError(
            f"{name}: unknown category {fields['category']!r}; expected one of {', '.join(CATEGORIES)}"
        )
    body = "\n".join(lines[4:]).strip()
    if not body:
        raise FragmentError(f"{name}: fragment text is empty")
    if not body.startswith("- "):
        raise FragmentError(f"{name}: fragment text must start with a '- ' list entry")
    return Fragment(
        issue=issue, bump=fields["bump"], category=fields["category"], text=body
    )


def validate_fragment(path: Path) -> Fragment:
    """Read and parse one fragment file."""
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise FragmentError(f"{path.name}: cannot read fragment") from exc
    return parse_fragment(text, path.name)


def write_fragment(
    directory: Path, issue: int, bump: str, category: str, text: str
) -> Path:
    """Write `directory/<issue>.md`, replacing an existing fragment of the same issue."""
    name = f"{issue}.md"
    rendered = f"---\nbump: {bump}\ncategory: {category}\n---\n\n{text.strip()}\n"
    parse_fragment(rendered, name)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(rendered.encode("utf-8"))
    return path


def read_fragments(directory: Path) -> tuple[tuple[Path, Fragment], ...]:
    """Return every fragment of `directory` except `README.md`, by ascending issue number."""
    if not directory.is_dir():
        return ()
    found = [
        (path, validate_fragment(path))
        for path in directory.glob("*.md")
        if path.is_file() and path.name != README
    ]
    return tuple(sorted(found, key=lambda item: item[1].issue))


def next_version(current: str, bumps: Iterable[str]) -> str:
    """Raise `current` by the highest level in `bumps`."""
    match = SEMVER_PATTERN.fullmatch(current)
    if not match or match.group(4) is not None or match.group(5) is not None:
        raise ReleaseError(
            f"version {current!r} must be X.Y.Z without pre-release or build"
        )
    levels = list(bumps)
    if not levels:
        raise ReleaseError("no bump levels to apply")
    unknown = sorted(set(levels) - set(BUMPS))
    if unknown:
        raise ReleaseError(f"unknown bump {unknown[0]!r}")
    major, minor, patch = (int(part) for part in match.group(1, 2, 3))
    highest = max(BUMPS.index(level) for level in levels)
    if highest == 2:
        return f"{major + 1}.0.0"
    if highest == 1:
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"
