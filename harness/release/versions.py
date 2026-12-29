"""Провайдеры версии, автоопределение корневого файла версии и разрешение `release.version_files`.

Провайдер читает и пишет версию одного формата файла. Запись меняет в тексте только значение
версии и проверяет результат повторным разбором: новая версия прочитана, а документ без поля
версии совпал с исходным. Расхождение останавливает запись до изменения файла.
"""

from __future__ import annotations

import copy
import json
import re
import tomllib
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePath

from harness.repo_map.manifests import MANIFEST_NAME

from .config import ReleaseConfig

SEMVER_PATTERN = re.compile(
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?"
)


class ReleaseError(ValueError):
    """Base error of the release version model."""


class VersionFileError(ReleaseError):
    """A version file cannot be read, parsed, located or holds a non-SemVer version."""


class VersionNotFoundError(ReleaseError):
    """A supported file has no version field."""


class NoVersionFileError(ReleaseError):
    """Auto-detection found no root version file."""


class AmbiguousVersionFilesError(ReleaseError):
    """Auto-detection found several root version files."""

    def __init__(self, candidates: tuple[str, ...]) -> None:
        self.candidates = candidates
        super().__init__(
            "several root version files found: "
            + ", ".join(candidates)
            + "; set release.version_files in .harness/project.json"
        )


class DivergentVersionsError(ReleaseError):
    """Configured version files hold different versions."""

    def __init__(self, versions: dict[str, str]) -> None:
        self.versions = versions
        super().__init__(
            "version files diverge: "
            + ", ".join(f"{name}={value}" for name, value in versions.items())
        )


Parse = Callable[[str], tuple[str, object]]
Locate = Callable[[str], tuple[int, int]]


def _require_semver(version: str) -> str:
    if not SEMVER_PATTERN.fullmatch(version):
        raise VersionFileError(f"version {version!r} is not SemVer 2.0.0")
    return version


def _cannot_locate() -> VersionFileError:
    return VersionFileError("cannot locate version")


@dataclass(frozen=True)
class VersionProvider:
    """Reads and writes the version of one file format."""

    name: str
    matches: Callable[[str], bool]
    read_text: Callable[[str], str]
    write_text: Callable[[str, str], str]

    def read(self, path: Path, label: str | None = None) -> str:
        """Read and validate the version; errors name `label` or the path."""
        name = str(path) if label is None else label
        text = self._text(path, name)
        try:
            return self.read_text(text)
        except ReleaseError as exc:
            raise type(exc)(f"{name}: {exc}") from exc

    def write(self, path: Path, version: str) -> None:
        text = self._text(path, str(path))
        try:
            updated = self.write_text(text, version)
        except ReleaseError as exc:
            raise type(exc)(f"{path}: {exc}") from exc
        path.write_bytes(updated.encode("utf-8"))

    @staticmethod
    def _text(path: Path, label: str) -> str:
        try:
            return path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise VersionFileError(f"{label}: cannot read version file") from exc


def _structured(
    name: str, matches: Callable[[str], bool], parse: Parse, locate: Locate
) -> VersionProvider:
    def read_text(text: str) -> str:
        return _require_semver(parse(text)[0])

    def write_text(text: str, version: str) -> str:
        _require_semver(version)
        current, rest = parse(text)
        start, end = locate(text)
        if text[start:end] != current:
            raise _cannot_locate()
        updated = text[:start] + version + text[end:]
        try:
            written, written_rest = parse(updated)
        except ReleaseError as exc:
            raise VersionFileError("version rewrite broke the file") from exc
        if written != version or written_rest != rest:
            raise VersionFileError("version rewrite changed other content")
        return updated

    return VersionProvider(name, matches, read_text, write_text)


# plain VERSION file


def _plain_span(text: str) -> tuple[int, int]:
    body = text.removesuffix("\n").removesuffix("\r")
    if "\n" in body or "\r" in body:
        raise VersionFileError("VERSION must hold one line")
    stripped = body.strip()
    if not stripped:
        raise VersionNotFoundError("VERSION is empty")
    start = body.index(stripped)
    return start, start + len(stripped)


def _plain_parse(text: str) -> tuple[str, object]:
    start, end = _plain_span(text)
    return text[start:end], (text[:start], text[end:])


# TOML: pyproject.toml and Cargo.toml

_TOML_VERSION_LINE = re.compile(
    r"""(\s*version\s*=\s*)(["'])([^"'\\\r\n]*)\2(\s*(?:#.*)?)"""
)


def _toml_load(text: str) -> dict[str, object]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise VersionFileError("cannot parse TOML") from exc


def _toml_table(
    data: dict[str, object], table: tuple[str, ...]
) -> dict[str, object] | None:
    node: object = data
    for key in table:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node if isinstance(node, dict) else None


def _toml_span(text: str, table: tuple[str, ...]) -> tuple[int, int]:
    header = re.compile(
        r"\s*\[\s*" + r"\s*\.\s*".join(map(re.escape, table)) + r"\s*\]\s*(?:#.*)?"
    )
    offset = 0
    inside = False
    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        if content.lstrip().startswith("["):
            inside = bool(header.fullmatch(content))
        elif inside:
            match = _TOML_VERSION_LINE.fullmatch(content)
            if match:
                return offset + match.start(3), offset + match.end(3)
        offset += len(line)
    raise _cannot_locate()


def _toml_document(
    data: dict[str, object], table: tuple[str, ...]
) -> tuple[str, object]:
    section = _toml_table(data, table)
    if section is None or "version" not in section:
        raise VersionNotFoundError("no version field")
    version = section["version"]
    if not isinstance(version, str):
        raise VersionFileError("version is not a string")
    rest = copy.deepcopy(data)
    del _toml_table(rest, table)["version"]  # type: ignore[union-attr]
    return version, rest


def _pyproject_parse(text: str) -> tuple[str, object]:
    data = _toml_load(text)
    project = _toml_table(data, ("project",))
    dynamic = project.get("dynamic") if project else None
    if isinstance(dynamic, list) and "version" in dynamic:
        raise VersionNotFoundError("version is dynamic")
    return _toml_document(data, ("project",))


def _cargo_table(data: dict[str, object]) -> tuple[str, ...]:
    package = _toml_table(data, ("package",))
    if package is not None and isinstance(package.get("version"), str):
        return ("package",)
    return ("workspace", "package")


def _cargo_parse(text: str) -> tuple[str, object]:
    data = _toml_load(text)
    return _toml_document(data, _cargo_table(data))


def _pyproject_locate(text: str) -> tuple[int, int]:
    return _toml_span(text, ("project",))


def _cargo_locate(text: str) -> tuple[int, int]:
    return _toml_span(text, _cargo_table(_toml_load(text)))


# package.json


def _json_load(text: str) -> dict[str, object]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise VersionFileError("cannot parse JSON") from exc
    if not isinstance(data, dict):
        raise VersionFileError("package.json is not an object")
    return data


def _json_parse(text: str) -> tuple[str, object]:
    data = _json_load(text)
    if "version" not in data:
        raise VersionNotFoundError("no version field")
    version = data.pop("version")
    if not isinstance(version, str):
        raise VersionFileError("version is not a string")
    return version, data


def _json_string_end(text: str, start: int) -> int:
    index = start + 1
    while text[index] != '"':
        index += 2 if text[index] == "\\" else 1
    return index + 1


def _json_skip_space(text: str, index: int) -> int:
    while index < len(text) and text[index] in " \t\r\n":
        index += 1
    return index


def _json_locate(text: str) -> tuple[int, int]:
    _json_load(text)
    spans: list[tuple[int, int] | None] = []
    depth = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char == '"':
            end = _json_string_end(text, index)
            colon = _json_skip_space(text, end)
            if (
                depth == 1
                and colon < len(text)
                and text[colon] == ":"
                and json.loads(text[index:end]) == "version"
            ):
                value = _json_skip_space(text, colon + 1)
                if text[value] == '"':
                    value_end = _json_string_end(text, value)
                    spans.append((value + 1, value_end - 1))
                else:
                    spans.append(None)
            index = end
            continue
        if char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
        index += 1
    if len(spans) != 1 or spans[0] is None or "\\" in text[spans[0][0] : spans[0][1]]:
        raise _cannot_locate()
    return spans[0]


# gradle.properties

_GRADLE_VERSION_LINE = re.compile(r"(\s*version\s*[=:]\s*)(\S(?:.*\S)?)(\s*)")


def _gradle_lines(text: str) -> list[tuple[int, str]]:
    """Return logical property lines with their offsets; comments and continuations are skipped."""
    lines: list[tuple[int, str]] = []
    offset = 0
    continued = False
    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        is_continuation = continued
        continued = content.endswith("\\") and not content.lstrip().startswith(
            ("#", "!")
        )
        if (
            not is_continuation
            and content.strip()
            and not content.lstrip().startswith(("#", "!"))
        ):
            lines.append((offset, content))
        offset += len(line)
    return lines


def _gradle_version_lines(text: str) -> list[tuple[int, re.Match[str]]]:
    return [
        (offset, match)
        for offset, content in _gradle_lines(text)
        if (match := _GRADLE_VERSION_LINE.fullmatch(content))
    ]


def _gradle_parse(text: str) -> tuple[str, object]:
    found = _gradle_version_lines(text)
    if not found:
        raise VersionNotFoundError("no version property")
    if len(found) > 1:
        raise VersionFileError("several version properties")
    offset, match = found[0]
    if match.group(2).endswith("\\"):
        raise _cannot_locate()
    rest = [
        content for line_offset, content in _gradle_lines(text) if line_offset != offset
    ]
    return match.group(2), rest


def _gradle_locate(text: str) -> tuple[int, int]:
    _gradle_parse(text)
    offset, match = _gradle_version_lines(text)[0]
    return offset + match.start(2), offset + match.end(2)


# .csproj

_CSPROJ_VERSION = re.compile(r"<Version(?:\s[^>]*)?>([^<]*)</Version>")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _csproj_root(text: str) -> ElementTree.Element:
    try:
        return ElementTree.fromstring(text.removeprefix("﻿"))
    except ElementTree.ParseError as exc:
        raise VersionFileError("cannot parse XML") from exc


def _csproj_shape(element: ElementTree.Element) -> object:
    is_version = _local_name(element.tag) == "Version"
    return (
        element.tag,
        sorted(element.attrib.items()),
        None if is_version else element.text,
        element.tail,
        [_csproj_shape(child) for child in element],
    )


def _csproj_parse(text: str) -> tuple[str, object]:
    root = _csproj_root(text)
    found = [
        element for element in root.iter() if _local_name(element.tag) == "Version"
    ]
    if not found:
        raise VersionNotFoundError("no <Version> element")
    if len(found) > 1:
        raise VersionFileError("several <Version> elements")
    return (found[0].text or "").strip(), _csproj_shape(root)


def _csproj_locate(text: str) -> tuple[int, int]:
    matches = list(_CSPROJ_VERSION.finditer(text))
    if len(matches) != 1:
        raise _cannot_locate()
    match = matches[0]
    raw = match.group(1)
    stripped = raw.strip()
    start = match.start(1) + raw.index(stripped) if stripped else match.start(1)
    return start, start + len(stripped)


PROVIDERS: tuple[VersionProvider, ...] = (
    _structured("plain", lambda name: name == "VERSION", _plain_parse, _plain_span),
    _structured(
        "pyproject",
        lambda name: name == "pyproject.toml",
        _pyproject_parse,
        _pyproject_locate,
    ),
    _structured(
        "cargo", lambda name: name == MANIFEST_NAME, _cargo_parse, _cargo_locate
    ),
    _structured(
        "package_json", lambda name: name == "package.json", _json_parse, _json_locate
    ),
    _structured(
        "gradle",
        lambda name: name == "gradle.properties",
        _gradle_parse,
        _gradle_locate,
    ),
    _structured(
        "csproj",
        lambda name: name.endswith(".csproj") and name != ".csproj",
        _csproj_parse,
        _csproj_locate,
    ),
)


def provider_for(path: Path | str) -> VersionProvider:
    """Select the provider by the file name."""
    name = PurePath(path).name
    for provider in PROVIDERS:
        if provider.matches(name):
            return provider
    raise VersionFileError(f"{name}: unsupported version file")


@dataclass(frozen=True)
class VersionResolution:
    """Version files in use and their common version."""

    files: tuple[str, ...]
    version: str


def detect_version_files(repo: Path) -> tuple[str, ...]:
    """Return root provider files that hold a version; a file without a version is not a candidate."""
    candidates: list[str] = []
    for path in sorted(repo.iterdir()):
        if not path.is_file():
            continue
        try:
            provider = provider_for(path)
        except VersionFileError:
            continue
        try:
            provider.read(path, path.name)
        except VersionNotFoundError:
            continue
        candidates.append(path.name)
    return tuple(candidates)


def resolve_version_files(repo: Path, config: ReleaseConfig) -> VersionResolution:
    """Resolve the version files in use and require one common version."""
    if config.version_files is not None:
        files = config.version_files
    else:
        files = detect_version_files(repo)
        if not files:
            raise NoVersionFileError(
                "no root version file found; set release.version_files in .harness/project.json"
            )
        if len(files) > 1:
            raise AmbiguousVersionFilesError(files)
    versions: dict[str, str] = {}
    for name in files:
        path = repo / name
        if not path.is_file():
            raise VersionFileError(f"{name}: version file does not exist")
        versions[name] = provider_for(path).read(path, name)
    if len(set(versions.values())) > 1:
        raise DivergentVersionsError(versions)
    return VersionResolution(files=tuple(files), version=next(iter(versions.values())))


_LOCAL_ROOT_SOURCES: tuple[dict[str, str], ...] = (
    {"virtual": "."},
    {"editable": "."},
    {"directory": "."},
)
_TOML_PACKAGE_HEADER = re.compile(r"\s*\[\[\s*package\s*\]\]\s*(?:#.*)?")


def _normalize_package_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _toml_package_version_span(text: str, package_index: int) -> tuple[int, int]:
    offset = 0
    current_index = -1
    inside = False
    spans: list[tuple[int, int]] = []
    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        if _TOML_PACKAGE_HEADER.fullmatch(content):
            current_index += 1
            inside = current_index == package_index
        elif content.lstrip().startswith("["):
            if inside:
                break
            inside = False
        elif inside:
            match = _TOML_VERSION_LINE.fullmatch(content)
            if match:
                spans.append((offset + match.start(3), offset + match.end(3)))
        offset += len(line)
    if len(spans) != 1:
        raise _cannot_locate()
    return spans[0]


def sync_uv_lock_version(pyproject_path: Path, version: str) -> Path | None:
    """Update the local root package version in a sibling `uv.lock`; return its path or None."""
    lock_path = pyproject_path.with_name("uv.lock")
    if not lock_path.is_file():
        return None
    _require_semver(version)

    pyproject_data = _toml_load(VersionProvider._text(pyproject_path, str(pyproject_path)))
    project = _toml_table(pyproject_data, ("project",))
    raw_name = project.get("name") if project is not None else None
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise VersionFileError(f"{pyproject_path}: missing [project].name for uv.lock sync")
    target_name = _normalize_package_name(raw_name)

    text = VersionProvider._text(lock_path, str(lock_path))
    data = _toml_load(text)
    packages = data.get("package")
    if not isinstance(packages, list):
        raise VersionFileError(f"{lock_path}: missing [[package]] array")
    matches = [
        (index, entry)
        for index, entry in enumerate(packages)
        if isinstance(entry, dict)
        and isinstance(entry.get("name"), str)
        and _normalize_package_name(entry["name"]) == target_name
        and entry.get("source") in _LOCAL_ROOT_SOURCES
    ]
    if len(matches) != 1:
        raise VersionFileError(
            f"{lock_path}: expected 1 local root package entry for {raw_name!r}, found {len(matches)}"
        )
    package_index, entry = matches[0]
    current = entry.get("version")
    if not isinstance(current, str):
        raise VersionFileError(f"{lock_path}: local package {raw_name!r} has no string version")

    start, end = _toml_package_version_span(text, package_index)
    if text[start:end] != current:
        raise VersionFileError(f"{lock_path}: cannot locate version for {raw_name!r}")
    updated = text[:start] + version + text[end:]
    updated_data = _toml_load(updated)
    updated_packages = updated_data.get("package")
    if not isinstance(updated_packages, list) or len(updated_packages) != len(packages):
        raise VersionFileError(f"{lock_path}: version rewrite changed package list")
    updated_entry = updated_packages[package_index]
    if not isinstance(updated_entry, dict) or updated_entry.get("version") != version:
        raise VersionFileError(f"{lock_path}: version rewrite failed verification")

    rest_before = copy.deepcopy(data)
    rest_after = copy.deepcopy(updated_data)
    before_packages = rest_before.get("package")
    after_packages = rest_after.get("package")
    if (
        not isinstance(before_packages, list)
        or not isinstance(after_packages, list)
        or not isinstance(before_packages[package_index], dict)
        or not isinstance(after_packages[package_index], dict)
    ):
        raise VersionFileError(f"{lock_path}: version rewrite changed package structure")
    del before_packages[package_index]["version"]
    del after_packages[package_index]["version"]
    if rest_after != rest_before:
        raise VersionFileError(f"{lock_path}: version rewrite changed other content")

    if updated != text:
        lock_path.write_bytes(updated.encode("utf-8"))
    return lock_path
