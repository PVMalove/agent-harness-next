"""Рёбра `manifest` из манифестов Cargo.

Cargo связывает файлы без импортов: корневой `Cargo.toml` workspace перечисляет манифесты
участников, а манифест пакета — корни его crate (`src/lib.rs`, `src/main.rs`, `[[bin]]`). Модуль
превращает эти связи в рёбра `manifest/high` между файлами карты. Path-зависимости
`[dependencies]` в рёбра не входят.
"""

from __future__ import annotations

import posixpath
import tomllib
from collections.abc import Iterator, Mapping
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from harness.repo_map.graph import Edge

MANIFEST_NAME = "Cargo.toml"


def _join(base: str, relative: str) -> str | None:
    """Путь `relative` от каталога `base` или `None`, если он выходит за корень репозитория."""
    joined = posixpath.normpath(posixpath.join(base, relative))
    if joined == ".." or joined.startswith("../") or joined.startswith("/"):
        return None
    return joined


def _strings(value: object) -> list[str]:
    """Строки списка TOML; значение другого вида даёт пустой список."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _matches(pattern: str, directory: str) -> bool:
    """Совпадает ли каталог с шаблоном участника: glob по сегментам, `*` не пересекает `/`."""
    pattern_parts = posixpath.normpath(pattern).split("/")
    directory_parts = directory.split("/")
    return len(pattern_parts) == len(directory_parts) and all(
        fnmatchcase(part, glob) for part, glob in zip(directory_parts, pattern_parts)
    )


def _workspace_targets(
    base: str, workspace: Mapping[str, object], manifests: set[str]
) -> Iterator[str]:
    """Манифесты участников workspace из `members` за вычетом `exclude`."""
    members = _strings(workspace.get("members"))
    excluded = _strings(workspace.get("exclude"))
    for manifest in sorted(manifests):
        directory = posixpath.dirname(manifest)
        if base:
            if not directory.startswith(f"{base}/"):
                continue
            directory = directory[len(base) + 1 :]
        elif not directory:
            continue
        if any(_matches(glob, directory) for glob in members) and not any(
            _matches(glob, directory) for glob in excluded
        ):
            yield manifest


def _package_targets(base: str, document: Mapping[str, object]) -> Iterator[str]:
    """Корни crate пакета: `[lib].path` или `src/lib.rs`, `[[bin]].path` и `src/main.rs`."""
    library = document.get("lib")
    library_path = library.get("path") if isinstance(library, dict) else None
    targets = [
        library_path if isinstance(library_path, str) else "src/lib.rs",
        "src/main.rs",
    ]
    binaries = document.get("bin")
    if isinstance(binaries, list):
        targets += [
            binary["path"]
            for binary in binaries
            if isinstance(binary, dict) and isinstance(binary.get("path"), str)
        ]
    for target in targets:
        joined = _join(base, target)
        if joined is not None:
            yield joined


def cargo_manifest_edges(manifests: Mapping[str, bytes], paths: set[str]) -> set[Edge]:
    """Рёбра `manifest/high` от манифестов Cargo к участникам workspace и корням crate.

    Учитываются только цели из `paths`; манифест, который не декодируется или не разбирается как
    TOML, рёбер не даёт и не прерывает построение карты.
    """
    known_manifests = {
        path for path in paths if posixpath.basename(path) == MANIFEST_NAME
    }
    edges: set[Edge] = set()
    for source, content in sorted(manifests.items()):
        try:
            document = tomllib.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError):
            continue
        base = posixpath.dirname(source)
        targets: set[str] = set()
        workspace = document.get("workspace")
        if isinstance(workspace, dict):
            targets.update(_workspace_targets(base, workspace, known_manifests))
        if isinstance(document.get("package"), dict):
            targets.update(_package_targets(base, document))
        edges.update(
            (source, target, "manifest", "high")
            for target in targets
            if target in paths and target != source
        )
    return edges
