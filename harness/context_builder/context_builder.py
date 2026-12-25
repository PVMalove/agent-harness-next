"""Детерминированный построитель контекстного пакета (Context Package) без LLM для пары коммитов base/candidate.

Родственный модуль для gate_runner.py: считывает состояние репозитория на двух зафиксированных коммитах
(через git plumbing, кроме локального каталога стандартов) и возвращает единую неизменяемую,
воспроизводимую структуру: точный diff, ограниченный набор начальных файлов с обоснованием выбора,
граф зависимостей и ссылок, сигнатуры файлов из Repo Map CLI, связанные тесты, краткие карточки
прецедентов ADR и хэш каждого включённого файла.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import TypedDict, cast

from ..errors import HarnessError
from ..fmea.ids import FmeaId
from ..memory.search import select_pointers
from ..repo_map.contract import validation_error as repo_map_validation_error
from ..repo_map.git_source import (
    RepoMapGitError,
    blob_contents as git_blob_contents,
    parse_name_status_z,
)
from ..repo_map.policy import (
    DEFAULT_MAX_TOKENS,
    RepoMapPolicy,
    load_policy,
    path_allowed,
)
from ..repo_map.policy import matches as _repo_map_matches
from ..repo_map.repo_map import build_map as build_repo_map
from ..standards.config import StandardsError, active_technologies
from ..standards.model import TIER_ORDER
from ..standards.validate import load_and_validate_catalog
from ..token_estimator import TOKEN_ESTIMATOR_VERSION
from ..token_estimator import estimate_tokens as estimate_tokens


class StandardsSlot(TypedDict, total=False):
    excluded_ids: list[str]
    documents: dict[str, dict[str, str]]
    audiences: dict[str, list[str]]


class ContextPackageError(HarnessError):
    """Не удалось собрать контекстный пакет или превышен настроенный лимит размера."""


_ADR_HEADING_RE: re.Pattern[str] = re.compile(r"^#\s+(.+)$", re.MULTILINE)
_SECTION_HEADING_RE: re.Pattern[str] = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")
_FENCE_RE: re.Pattern[str] = re.compile(r"^\s{0,3}(```|~~~)")

_REPO_MAP_CONTRACT_REMEDY = "inspect harness/repo_map/repo_map.schema.json and the Repo Map output for a contract drift"
# Bound for one Git plumbing read (`diff`, `cat-file`, `ls-tree`) of the pinned commits.
GIT_TIMEOUT_SECONDS = 60
# At most this many left-out files are named in `map_selection.excluded`; the counts stay exact.
MAP_SELECTION_LIMIT = 200
# Why a policy-allowed file is not in the task map, in the order `map_selection.excluded` lists them:
# the Repo Map left it out for its token budget (`budget`) or because no edge reaches it from the
# seeds (`unreachable`), as its `omitted` field names; or the file is in the Repo Map, but no edge
# reaches it from the starting files within `symbol_graph_depth` (`no-path`).
EXCLUSION_REASONS = ("budget", "unreachable", "no-path")
# `map_selection.reasons_version`: 2 since the reasons `budget` and `unreachable` come from the
# Repo Map and `unreachable` counts those files (`no_path` counts `no-path`). A package without it
# blamed every policy-allowed file outside the Repo Map on the budget and counted `no-path` files
# in `unreachable`.
MAP_SELECTION_REASONS_VERSION = 2


@dataclass(frozen=True)
class SectionPointer:
    """Указатель на заголовок и диапазон строк раздела Markdown-документа."""

    heading: str
    level: int
    start_line: int
    end_line: int


@dataclass(frozen=True)
class StartingFile:
    """Начальный файл для исследования контекста задачи с обоснованием выбора."""

    path: str
    reason: str
    # Non-empty only for a large Markdown or Python file seeded as an index: the role reads only the
    # line ranges it needs, and the package charges the index instead of the whole file.
    sections: list[SectionPointer] = field(default_factory=list)
    # 1..10 usefulness score assigned before selecting the top starting files.
    utility_score: int | None = None


@dataclass(frozen=True)
class PrecedentCard:
    """Карточка архитектурного решения (ADR) или прецедента."""

    id: str
    title: str
    summary: str


@dataclass(frozen=True)
class ContextPackage:
    """Неизменяемый контекстный пакет задачи, включающий diff, файлы и граф связей."""

    base_commit: str
    candidate_commit: str
    diff: str
    starting_files: list[StartingFile]
    symbol_graph: dict[str, dict[str, list[str]]]
    related_tests: list[str]
    precedent_cards: list[PrecedentCard]
    file_hashes: dict[str, str]
    size_bytes: int
    estimated_tokens: int
    # Schema version 5: a symbol graph node names its low-confidence (`ambiguous-name-ref`)
    # references in `ambiguous_references`/`ambiguous_referenced_by`, and `map_selection` records
    # the files the task map left out (`_map_selection`).
    schema_version: int = 5
    goal: str = ""
    definition_of_done: list[str] = field(default_factory=list)
    standards: StandardsSlot = field(default_factory=StandardsSlot)
    memory: dict[str, object] = field(default_factory=dict)
    parser: str = "path-only"
    parser_provenance: dict[str, object] | None = None
    token_estimator_version: str = TOKEN_ESTIMATOR_VERSION
    map_selection: dict[str, object] = field(default_factory=dict)

    def to_json(self) -> str:
        """Сериализовать контекстный пакет в форматированную строку JSON."""
        return (
            json.dumps(asdict(self), ensure_ascii=False, indent=2, sort_keys=True)
            + "\n"
        )


def _run_git(repository: Path, *args: str) -> str:
    """Выполнить команду Git в репозитории с ограничением по времени и вернуть stdout."""
    try:
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["git", "-C", str(repository), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise ContextPackageError(
            f"git {' '.join(args)} did not finish within {GIT_TIMEOUT_SECONDS} seconds",
            fmea=FmeaId.GIT_TIMEOUT,
        ) from exc
    except OSError as exc:
        raise ContextPackageError(
            f"could not run git {' '.join(args)}: {exc}",
            fmea=FmeaId.GIT_NOT_FOUND,
        ) from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise ContextPackageError(
            f"git {' '.join(args)} failed: {detail or 'unknown error'}",
            remedy=f"inspect the git error above and fix the repository/commit refs before retrying 'git {' '.join(args)}'",
        )
    return result.stdout


def _context_error(
    message: str, *, remedy: str, fmea: FmeaId | None
) -> ContextPackageError:
    if fmea is not None:
        return ContextPackageError(message, fmea=fmea)
    return ContextPackageError(message, remedy=remedy)


def _read_files(repository: Path, commit: str, paths: list[str]) -> dict[str, str]:
    """Прочитать содержимое набора файлов коммита батчем через `git cat-file --batch`."""
    unique_paths = list(dict.fromkeys(paths))
    if not unique_paths:
        return {}
    batchable = [path for path in unique_paths if "\n" not in path]
    result: dict[str, str] = {}
    if batchable:
        try:
            raw_blobs = git_blob_contents(
                repository, commit, batchable, GIT_TIMEOUT_SECONDS
            )
        except RepoMapGitError as exc:
            fmea = (
                FmeaId.GIT_TIMEOUT
                if exc.fmea is FmeaId.REPO_MAP_GIT_TIMEOUT
                else exc.fmea
            )
            raise _context_error(exc.message, remedy=exc.remedy, fmea=fmea) from exc
        for path in batchable:
            blob = raw_blobs.get(path)
            if blob is None:
                raise ContextPackageError(
                    f"git cat-file --batch could not read blob {commit}:{path}",
                    remedy="verify that the pinned commit contains all referenced tracked files",
                )
            result[path] = blob.decode("utf-8", errors="replace")
    for path in unique_paths:
        if path not in result:
            result[path] = _run_git(repository, "show", f"{commit}:{path}")
    return result


def _read_file(repository: Path, commit: str, path: str) -> str:
    """Прочитать содержимое одного файла на указанном коммите."""
    return _read_files(repository, commit, [path])[path]


_IDENTIFIER_RE: re.Pattern[str] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_REDACTED_SYMBOL_MARKER = "[REDACTED-SYMBOL]"


def _load_repo_map_policy(repository: Path) -> RepoMapPolicy:
    """Загрузить политику Repo Map из `.harness/orchestration.json` один раз на сборку пакета."""
    try:
        return load_policy(
            repository / ".harness" / "orchestration.json", explicit=False
        )
    except HarnessError as exc:
        raise _context_error(
            f"Repo Map failed: {exc.message}", remedy=exc.remedy, fmea=exc.fmea
        ) from exc


def _redact_symbol_patterns(repository: Path) -> tuple[str, ...]:
    """Загрузить шаблоны скрываемых символов из `repo_map_policy.redact_symbols` тем же способом, что и Repo Map."""
    return _load_repo_map_policy(repository).redact_symbols


def _redact_symbols(text: str, patterns: tuple[str, ...]) -> str:
    """Заменить каждый идентификатор, соответствующий шаблонам `redact_symbols`, на фиксированный маркер."""
    if not patterns or not text:
        return text
    return _IDENTIFIER_RE.sub(
        lambda match: (
            _REDACTED_SYMBOL_MARKER
            if _repo_map_matches(match.group(0), patterns)
            else match.group(0)
        ),
        text,
    )


def _changed_files(
    repository: Path, base_commit: str, candidate_commit: str
) -> list[tuple[str, str]]:
    """Получить список изменённых файлов и их статусов между base_commit и candidate_commit.

    `-z` даёт пути без кавычек и escape-последовательностей (`core.quotePath`), поэтому путь с
    не-ASCII символами совпадает с путём из Repo Map.
    """
    output: str = _run_git(
        repository, "diff", "--name-status", "-z", base_commit, candidate_commit
    )
    return [
        (item.path, item.status)
        for item in sorted(parse_name_status_z(output), key=lambda entry: entry.path)
    ]


def _run_repo_map(
    repository: Path,
    commit: str,
    seeds: list[str],
    *,
    policy: RepoMapPolicy | None = None,
) -> dict[str, object]:
    """Вызвать `repo_map.build_map(...)` in-process и проверить соответствие JSON-контракту."""
    effective_policy = (
        policy if policy is not None else _load_repo_map_policy(repository)
    )
    max_tokens = (
        effective_policy.max_tokens
        if effective_policy.max_tokens is not None
        else DEFAULT_MAX_TOKENS
    )
    try:
        raw_output = build_repo_map(
            repository,
            commit,
            max_tokens,
            seeds,
            effective_policy,
        )
    except HarnessError as exc:
        raise _context_error(
            f"Repo Map failed: {exc.message}", remedy=exc.remedy, fmea=exc.fmea
        ) from exc
    except ValueError as exc:
        raise ContextPackageError(
            f"Repo Map failed: {exc}",
            remedy="inspect the Repo Map input and project policy, then retry",
        ) from exc
    except OSError as exc:
        raise ContextPackageError(
            f"Repo Map failed: {exc}",
            remedy="inspect the repository permissions and Repo Map dependencies, then retry",
        ) from exc

    try:
        parsed: object = json.loads(raw_output)
    except json.JSONDecodeError as exc:
        raise ContextPackageError(
            f"Repo Map produced invalid JSON: {exc}",
            remedy="inspect the Repo Map output for a truncated or malformed write and fix it upstream",
        ) from exc

    if not isinstance(parsed, dict):
        raise ContextPackageError(
            "Repo Map JSON contract violation: top-level payload is not an object",
            remedy=_REPO_MAP_CONTRACT_REMEDY,
        )
    payload: dict[str, object] = cast(dict[str, object], parsed)

    if payload.get("schema_version") != 1:
        raise ContextPackageError(
            f"Repo Map JSON contract violation: schema_version {payload.get('schema_version')!r} is not the supported 1",
            remedy="upgrade context_builder.py to support the new Repo Map schema_version, or pin Repo Map to schema_version 1",
        )
    problem = repo_map_validation_error(payload)
    if problem is not None:
        raise ContextPackageError(
            f"Repo Map JSON contract violation: {problem}",
            remedy=_REPO_MAP_CONTRACT_REMEDY,
        )
    return payload


def _parse_repo_map_files(
    payload: dict[str, object],
) -> tuple[list[str], dict[str, list[str]]]:
    """Извлечь отсортированный список путей файлов и их сигнатуры из ответа Repo Map."""
    entries: object = payload.get("files")
    if not isinstance(entries, list):
        raise ContextPackageError(
            "Repo Map JSON contract violation: 'files' is not a list",
            remedy=_REPO_MAP_CONTRACT_REMEDY,
        )
    paths: list[str] = []
    signatures_by_path: dict[str, list[str]] = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise ContextPackageError(
                "Repo Map JSON contract violation: a 'files' entry is missing a string 'path'",
                remedy=_REPO_MAP_CONTRACT_REMEDY,
            )
        path: str = cast(str, entry["path"])
        paths.append(path)
        signatures: object = entry.get("signatures")
        if isinstance(signatures, list) and signatures:
            signatures_by_path[path] = [str(item) for item in signatures]
    return sorted(paths), signatures_by_path


def _import_and_reference_graphs(
    payload: dict[str, object], files: list[str]
) -> tuple[dict[str, set[str]], dict[str, set[str]], dict[str, set[str]]]:
    """Разделить рёбра Repo Map на граф импортов, аддитивный граф ссылок по именам и его часть
    низкой уверенности: ссылки только вида `ambiguous-name-ref`, без `unique-name-ref` той же пары.

    Импорт всегда `import`/`high`, ребро Cargo `manifest`/`high` тоже идёт в граф импортов;
    ссылка вне третьего графа — `unique-name-ref`/`medium`.
    """
    entries: object = payload.get("edges")
    if not isinstance(entries, list):
        raise ContextPackageError(
            "Repo Map JSON contract violation: 'edges' is not a list",
            remedy=_REPO_MAP_CONTRACT_REMEDY,
        )
    import_graph: dict[str, set[str]] = {path: set() for path in files}
    reference_graph: dict[str, set[str]] = {path: set() for path in files}
    unique: set[tuple[str, str]] = set()
    ambiguous: set[tuple[str, str]] = set()
    for edge in entries:
        if not isinstance(edge, dict):
            continue
        source: object = edge.get("source")
        target: object = edge.get("target")
        kind: object = edge.get("kind")
        if not isinstance(source, str) or not isinstance(target, str):
            continue
        # A Cargo `manifest` edge links files as firmly as an import, so it joins the import graph.
        if kind in ("import", "manifest"):
            import_graph.setdefault(source, set()).add(target)
        elif kind in ("unique-name-ref", "ambiguous-name-ref"):
            reference_graph.setdefault(source, set()).add(target)
            (unique if kind == "unique-name-ref" else ambiguous).add((source, target))
    low_graph: dict[str, set[str]] = {}
    for source, target in ambiguous - unique:
        low_graph.setdefault(source, set()).add(target)
    return import_graph, reference_graph, low_graph


def _parser_provenance_from_repo_map(payload: dict[str, object]) -> dict[str, object]:
    """Извлечь метаданные парсера и происхождения анализа из ответа Repo Map."""
    tier: object = payload.get("tier")
    parser: object = payload.get("parser")
    degradation_reason: object = payload.get("degradation_reason")
    token_estimator_version: object = payload.get("token_estimator_version")
    nested_provenance: object = payload.get("parser_provenance")
    if (
        not isinstance(tier, str)
        or not isinstance(parser, str)
        or not isinstance(degradation_reason, str)
        or not isinstance(token_estimator_version, str)
        or not isinstance(nested_provenance, dict)
    ):
        raise ContextPackageError(
            "Repo Map JSON contract violation: tier/parser/degradation_reason/"
            "token_estimator_version/parser_provenance have an unexpected type",
            remedy=_REPO_MAP_CONTRACT_REMEDY,
        )
    return {
        "tier": tier,
        "parser": parser,
        "degradation_reason": degradation_reason,
        "token_estimator_version": token_estimator_version,
        "parser_provenance": nested_provenance,
    }


def _fallback_excerpt(text: str) -> list[str]:
    """Сформировать детерминированную выдержку строк для файла без сигнатур Repo Map."""
    return text.splitlines()[:30]


def _dependency_context(
    import_graph: dict[str, set[str]],
    seeds: list[str],
    files: dict[str, str],
    signatures_by_path: dict[str, list[str]],
) -> dict[str, list[str]]:
    """Собрать контекст только для прямых локальных зависимостей начальных файлов."""
    seed_paths: set[str] = set(seeds)
    direct_dependencies: list[str] = sorted(
        {
            target
            for seed in seed_paths
            for target in import_graph.get(seed, set())
            if target not in seed_paths
        }
    )
    context: dict[str, list[str]] = {}
    for path in direct_dependencies:
        signatures: list[str] | None = signatures_by_path.get(path)
        if signatures:
            context[path] = signatures
            continue
        context[path] = _fallback_excerpt(files.get(path, ""))
    return context


def _bounded_symbol_graph(
    import_graph: dict[str, set[str]],
    imported_by: dict[str, set[str]],
    reference_graph: dict[str, set[str]],
    referenced_by: dict[str, set[str]],
    seeds: list[str],
    depth: int,
) -> dict[str, dict[str, list[str]]]:
    """Построить ограниченный по глубине граф связей символов от начальных вершин."""

    def neighbours(node: str) -> set[str]:
        """Получить множество смежных вершин в графе (импорты, обратные импорты и ссылки)."""
        return (
            import_graph.get(node, set())
            | imported_by.get(node, set())
            | reference_graph.get(node, set())
            | referenced_by.get(node, set())
        )

    visited: set[str] = set()
    frontier: list[str] = list(dict.fromkeys(seeds))
    for _ in range(depth + 1):
        if not frontier:
            break
        visited.update(frontier)
        next_frontier: list[str] = []
        for node in frontier:
            for neighbour in neighbours(node):
                if neighbour not in visited:
                    next_frontier.append(neighbour)
        frontier = list(dict.fromkeys(next_frontier))

    return {
        path: {
            "imports": sorted(import_graph.get(path, ())),
            "imported_by": sorted(imported_by.get(path, ())),
            "references": sorted(reference_graph.get(path, ())),
            "referenced_by": sorted(referenced_by.get(path, ())),
        }
        for path in sorted(visited)
    }


def _mark_low_confidence(
    symbol_graph: dict[str, dict[str, list[str]]], low_graph: dict[str, set[str]]
) -> None:
    """Назвать у каждой вершины ссылки низкой уверенности в обе стороны; пустой список не пишется,
    чтобы граф, который входит в бюджет пакета, не рос без нужды."""
    low_by: dict[str, set[str]] = {}
    for source, targets in low_graph.items():
        for target in targets:
            low_by.setdefault(target, set()).add(source)
    for path, node in symbol_graph.items():
        for key, graph in (
            ("ambiguous_references", low_graph),
            ("ambiguous_referenced_by", low_by),
        ):
            paths = sorted(graph.get(path, ()))
            if paths:
                node[key] = paths


def _map_selection(
    repository: Path,
    commit: str,
    repo_map_files: set[str],
    graph_paths: set[str],
    *,
    omitted: Mapping[str, list[str]] | None,
    repo_map_tokens: int,
    symbol_graph_depth: int,
    memory_max_tokens: int,
    package_max_tokens: int | None,
    seed_paths: list[str],
    seeds_truncated: list[str],
    policy: RepoMapPolicy | None = None,
) -> dict[str, object]:
    """Что карта задачи оставила за бортом и почему, с точными счётчиками.

    `seed_paths` — seeds вызова без повторов (входит в идентичность пакета), `seeds_truncated` —
    seeds, которые отрезал потолок `max_starting_files`.

    Причины `budget` и `unreachable` берутся из поля `omitted` выдачи Repo Map (только для файлов,
    разрешённых политикой); выдача без него (старый CLI) даёт для них `None` и ни одного пути. Файл
    Repo Map вне графа — `no-path`. Первые `MAP_SELECTION_LIMIT` файлов перечислены в порядке
    `EXCLUSION_REASONS`, затем по пути. Файлы, которые исключила сама политика, только считаются:
    их пути не записываются. `repo_map_tokens` — `estimated_tokens` самой Repo Map, для шкалы
    против `repo_map_policy.max_tokens`.
    """
    effective_policy = (
        policy if policy is not None else _load_repo_map_policy(repository)
    )
    tracked = [
        path
        for path in _run_git(
            repository, "ls-tree", "-r", "-z", "--name-only", commit
        ).split("\0")
        if path
    ]
    allowed = {path for path in tracked if path_allowed(path, effective_policy)}
    budget, unreachable = (
        (
            sorted(set(omitted["budget"]) & allowed),
            sorted(set(omitted["unreachable"]) & allowed),
        )
        if omitted is not None
        else (None, None)
    )
    by_reason = {
        "budget": budget or [],
        "unreachable": unreachable or [],
        "no-path": sorted(repo_map_files - graph_paths),
    }
    excluded = [
        {"path": path, "reason": reason}
        for reason in EXCLUSION_REASONS
        for path in by_reason[reason]
    ]
    return {
        "reasons_version": MAP_SELECTION_REASONS_VERSION,
        "policy_allowed": len(allowed),
        "policy_excluded": len(tracked) - len(allowed),
        "repo_map_files": len(repo_map_files),
        "repo_map_tokens": repo_map_tokens,
        "included": len(graph_paths),
        "budget_excluded": None if budget is None else len(budget),
        "unreachable": None if unreachable is None else len(unreachable),
        "no_path": len(by_reason["no-path"]),
        "excluded": excluded[:MAP_SELECTION_LIMIT],
        "excluded_truncated": len(excluded) > MAP_SELECTION_LIMIT,
        "symbol_graph_depth": symbol_graph_depth,
        "memory_max_tokens": memory_max_tokens,
        "package_max_tokens": package_max_tokens,
        "seed_paths": seed_paths,
        "seeds_truncated": seeds_truncated,
    }


_JUNK_BASENAMES: frozenset[str] = frozenset({"__init__.py", "__main__.py"})
_LOCK_BASENAMES: frozenset[str] = frozenset(
    {
        "uv.lock",
        "package-lock.json",
        "cargo.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "yarn.lock",
    }
)
_BOILERPLATE_BASENAMES: frozenset[str] = frozenset({"conftest.py", "catalog.json"})
_CORE_SOURCE_SUFFIXES: frozenset[str] = frozenset(
    {
        ".py",
        ".rs",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".cs",
        ".go",
        ".java",
        ".kt",
        ".swift",
    }
)
_CONFIG_DATA_SUFFIXES: frozenset[str] = frozenset(
    {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg"}
)


def _blob_sizes(repo: Path, commit: str, paths: list[str]) -> dict[str, int]:
    """Read blob byte sizes at `commit` in one git ls-tree call; returns {} on error."""
    if not paths:
        return {}
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo), "ls-tree", "-l", commit, "--", *paths],
            text=True,
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if completed.returncode != 0:
        return {}
    sizes: dict[str, int] = {}
    for line in completed.stdout.splitlines():
        if "\t" not in line:
            continue
        meta, path = line.split("\t", 1)
        fields = meta.split()
        if len(fields) >= 4 and fields[3].isdigit():
            sizes[path] = int(fields[3])
    return sizes


def score_starting_file(
    path: str,
    *,
    status: str | None = None,
    is_required: bool = False,
    is_neighbor: bool = False,
    graph_degree: int = 0,
    file_bytes: int | None = None,
) -> int:
    """Rate a candidate starting file on a deterministic 1..10 usefulness scale."""
    if is_required:
        return 10

    if status == "deleted":
        score = 3.0
    elif status is not None:
        score = 7.0
    elif is_neighbor:
        score = 5.0
    else:
        score = 4.0

    basename = path.rsplit("/", 1)[-1].lower()
    suffix = f".{basename.rsplit('.', 1)[-1]}" if "." in basename else ""
    is_test = "/tests/" in f"/{path}" and (
        basename.startswith("test_")
        or basename.endswith(("_test.py", ".test.ts", ".spec.ts"))
    )

    is_lock_or_gen = basename in _LOCK_BASENAMES or basename.endswith(
        (".lock", ".min.js", ".min.css", ".map", ".snap")
    )
    is_junk = basename in _JUNK_BASENAMES
    is_boilerplate = basename in _BOILERPLATE_BASENAMES or ".generated." in basename
    is_config_data = suffix in _CONFIG_DATA_SUFFIXES

    if is_lock_or_gen:
        score -= 5.0
    elif is_junk:
        score -= 4.0
    elif is_boilerplate:
        score -= 3.0
    elif is_test:
        score -= 1.0
    elif suffix == ".md":
        score -= 1.0
    elif is_config_data:
        score -= 0.5
    elif suffix in _CORE_SOURCE_SUFFIXES:
        score += 1.0

    if file_bytes is not None:
        if file_bytes <= 200:
            score -= 2.0
        elif file_bytes <= 500:
            score -= 1.0
        elif file_bytes >= 1500 and not (
            is_lock_or_gen or is_junk or is_boilerplate or is_config_data
        ):
            score += 0.5

    if graph_degree > 0:
        score += min(1.5, graph_degree * 0.3)

    return max(1, min(10, round(score)))


def _select_starting_files(
    changed: list[tuple[str, str]],
    graph: dict[str, set[str]],
    imported_by: dict[str, set[str]],
    *,
    min_files: int,
    max_files: int,
    required: list[str] | None = None,
    file_sizes: dict[str, int] | None = None,
) -> list[StartingFile]:
    """Выбрать начальные файлы для исследования контекста, ранжируя их по полезности (1..10)."""
    sizes = file_sizes or {}
    status_by_path: dict[str, str] = {path: status for path, status in changed}
    reasons: dict[str, str] = {
        path: f"changed in diff ({status})" for path, status in changed
    }
    required_list = list(dict.fromkeys(required or []))
    required_set = set(required_list)
    reasons.update(
        {path: "explicit read input at pinned snapshot" for path in required_list}
    )

    def _degree(path: str) -> int:
        return len(graph.get(path, ())) + len(imported_by.get(path, ()))

    scores: dict[str, int] = {
        path: score_starting_file(
            path,
            status=status_by_path.get(path),
            is_required=path in required_set,
            graph_degree=_degree(path),
            file_bytes=sizes.get(path),
        )
        for path in reasons
    }
    non_required = sorted(
        set(reasons) - required_set,
        key=lambda path: (-scores[path], path),
    )
    ordered: list[str] = [*required_list, *non_required]

    if len(ordered) > max_files:
        return [
            StartingFile(path=path, reason=reasons[path], utility_score=scores[path])
            for path in ordered[:max_files]
        ]

    if len(ordered) >= min_files:
        return [
            StartingFile(path=path, reason=reasons[path], utility_score=scores[path])
            for path in ordered
        ]

    changed_set: set[str] = set(ordered)
    neighbor_reasons: dict[str, str] = {}
    for path in ordered:
        for target in sorted(graph.get(path, ())):
            if target not in changed_set and target not in neighbor_reasons:
                neighbor_reasons[target] = f"imports changed file {path}"
        for source in sorted(imported_by.get(path, ())):
            if source not in changed_set and source not in neighbor_reasons:
                neighbor_reasons[source] = f"imported by changed file {path}"

    neighbor_scores: dict[str, int] = {
        path: score_starting_file(
            path,
            is_neighbor=True,
            graph_degree=_degree(path),
            file_bytes=sizes.get(path),
        )
        for path in neighbor_reasons
    }
    for extra_path in sorted(
        neighbor_reasons, key=lambda path: (-neighbor_scores[path], path)
    ):
        if extra_path in reasons:
            continue
        reasons[extra_path] = neighbor_reasons[extra_path]
        scores[extra_path] = neighbor_scores[extra_path]
        ordered.append(extra_path)
        if len(ordered) >= min_files:
            break

    if len(ordered) < min_files:
        raise ContextPackageError(
            f"only {len(ordered)} starting file(s) available (changed files plus their direct "
            f"import-graph neighbours) but min_starting_files={min_files}; fails clearly rather "
            "than silently returning fewer than the configured minimum",
            fmea=FmeaId.CONTEXT_PACKAGE_STARTING_FILES_SHORT,
        )

    ordered.sort(key=lambda path: (-scores[path], path))
    return [
        StartingFile(path=path, reason=reasons[path], utility_score=scores[path])
        for path in ordered
    ]


def _related_tests(
    import_graph: dict[str, set[str]],
    files: list[str],
    starting_paths: set[str],
) -> list[str]:
    """Найти связанные тест-файлы, импортирующие хотя бы один из начальных файлов."""
    related = []
    for path in files:
        name: str = path.rsplit("/", 1)[-1]
        is_test_file: bool = "/tests/" in f"/{path}" and (
            name.startswith("test_") or name.endswith("_test.py")
        )
        if not is_test_file:
            continue
        if import_graph.get(path, set()) & starting_paths:
            related.append(path)
    return sorted(related)


def _precedent_cards(
    repository: Path, commit: str, files: list[str], keywords: set[str]
) -> list[PrecedentCard]:
    """Сформировать карточки релевантных ADR-прецедентов на основе ключевых слов (батчевое чтение)."""
    adr_files: list[str] = sorted(
        path for path in files if path.startswith("docs/adr/") and path.endswith(".md")
    )
    if not adr_files:
        return []
    adr_contents = _read_files(repository, commit, adr_files)
    scored: list[tuple[int, str, PrecedentCard]] = []
    for path in adr_files:
        content: str = adr_contents[path]
        haystack: str = f"{path} {content}".casefold()
        score: int = sum(
            1 for keyword in keywords if keyword and keyword.casefold() in haystack
        )
        if score <= 0:
            continue
        heading_match: re.Match[str] | None = _ADR_HEADING_RE.search(content)
        title: str = heading_match.group(1).strip() if heading_match else path
        paragraphs: list[str] = [
            block.strip()
            for block in content.split("\n\n")
            if block.strip() and not block.strip().startswith("#")
        ]
        summary: str = (paragraphs[0] if paragraphs else "")[:400]
        stem: str = path.rsplit("/", 1)[-1].removesuffix(".md")
        scored.append(
            (score, path, PrecedentCard(id=stem, title=title, summary=summary))
        )
    scored.sort(key=lambda entry: (-entry[0], entry[1]))
    return [card for _, _, card in scored]


def _markdown_sections(
    text: str, redact_patterns: tuple[str, ...] = ()
) -> list[SectionPointer]:
    """Извлечь заголовки ATX уровней 1-3 вне блоков кода с диапазонами строк."""
    lines: list[str] = text.split("\n")
    starts: list[tuple[int, int, str]] = []
    in_fence: bool = False
    for number, line in enumerate(lines, start=1):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        match = None if in_fence else _SECTION_HEADING_RE.match(line)
        if match:
            starts.append(
                (
                    number,
                    len(match.group(1)),
                    _redact_symbols(match.group(2), redact_patterns),
                )
            )
    ends: list[int] = [number - 1 for number, _, _ in starts[1:]] + [len(lines)]
    return [
        SectionPointer(heading=heading, level=level, start_line=start, end_line=end)
        for (start, level, heading), end in zip(starts, ends)
    ]


_PythonDefinition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
_PYTHON_DEFINITION_KEYWORDS: dict[type[ast.AST], str] = {
    ast.ClassDef: "class",
    ast.AsyncFunctionDef: "async def",
    ast.FunctionDef: "def",
}


def _definition_pointer(
    node: _PythonDefinition,
    level: int,
    redact_patterns: tuple[str, ...] = (),
) -> SectionPointer:
    """Построить указатель на определение: диапазон начинается с первого декоратора; имя редактируется после AST."""
    name: str = _redact_symbols(node.name, redact_patterns)
    return SectionPointer(
        heading=f"{_PYTHON_DEFINITION_KEYWORDS[type(node)]} {name}",
        level=level,
        start_line=min([node.lineno, *(item.lineno for item in node.decorator_list)]),
        end_line=cast(int, node.end_lineno),
    )


def _module_code_pointer(
    lines: list[str], covered: int, until: int
) -> SectionPointer | None:
    """Указатель на код вне определений между строками `covered` и `until`, если там есть код."""
    if not any(line.strip() for line in lines[covered:until]):
        return None
    return SectionPointer(
        heading="module header" if covered == 0 else "module code",
        level=1,
        start_line=covered + 1,
        end_line=until,
    )


def _python_sections(
    text: str, redact_patterns: tuple[str, ...] = ()
) -> list[SectionPointer]:
    """Извлечь индекс Python-файла: код вне определений, функции, классы и методы классов с диапазонами строк.

    AST строится по исходному (нередактированному) тексту без текстовой подмены `[REDACTED-SYMBOL]`
    до `ast.parse()`, а политика `redact_patterns` применяется уже к заголовкам `SectionPointer`.
    """
    try:
        tree: ast.Module = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    lines: list[str] = text.splitlines()
    sections: list[SectionPointer] = []
    covered: int = 0
    for node in tree.body:
        if not isinstance(node, _PythonDefinition):
            continue
        pointer: SectionPointer = _definition_pointer(node, 1, redact_patterns)
        gap = _module_code_pointer(lines, covered, pointer.start_line - 1)
        sections.extend([gap] if gap else [])
        sections.append(pointer)
        covered = pointer.end_line
        if isinstance(node, ast.ClassDef):
            sections.extend(
                _definition_pointer(child, 2, redact_patterns)
                for child in node.body
                if isinstance(child, _PythonDefinition)
            )
    if not sections:
        return []
    tail = _module_code_pointer(lines, covered, len(lines))
    return [*sections, *([tail] if tail else [])]


def _file_sections(
    path: str,
    raw_text: str,
    *,
    redacted_text: str | None = None,
    redact_patterns: tuple[str, ...] = (),
) -> list[SectionPointer]:
    """Построить индекс разделов файла по расширению: Markdown или Python, иначе пустой список."""
    if path.endswith(".md"):
        return _markdown_sections(raw_text, redact_patterns)
    if path.endswith(".py"):
        sections = _python_sections(raw_text, redact_patterns)
        basis = redacted_text if redacted_text is not None else raw_text
        # An index dearer than the file (e.g. thousands of one-line functions) saves nothing.
        if estimate_tokens(_sections_payload(sections)) < estimate_tokens(basis):
            return sections
    return []


def _sections_payload(sections: list[SectionPointer]) -> str:
    """Сериализовать индекс разделов так, как он попадает в полезную нагрузку пакета."""
    return json.dumps([asdict(section) for section in sections], ensure_ascii=False)


def _precedent_cards_payload(cards: list[PrecedentCard]) -> str:
    """Сериализовать список карточек прецедентов так, как он попадает в нагрузку пакета."""
    return json.dumps(
        [asdict(card) for card in cards],
        ensure_ascii=False,
        sort_keys=True,
    )


def _cap_precedent_cards(
    cards: list[PrecedentCard],
    *,
    max_cards: int | None,
    max_tokens: int | None,
) -> list[PrecedentCard]:
    """Ограничить список карточек префиксом по числу карточек и бюджету токенов."""
    if max_cards == 0 or max_tokens == 0:
        return []
    bounded = cards if max_cards is None else cards[:max_cards]
    if max_tokens is None:
        return list(bounded)
    selected: list[PrecedentCard] = []
    for card in bounded:
        candidate = [*selected, card]
        if estimate_tokens(_precedent_cards_payload(candidate)) > max_tokens:
            break
        selected = candidate
    return selected


def _section_token_breakdown(
    *,
    diff: str,
    starting_contents: list[str],
    precedent_cards: list[PrecedentCard],
    memory: dict[str, object],
) -> dict[str, int]:
    """Оценить вклад основных секций пакета в общий бюджет токенов."""
    return {
        "diff": estimate_tokens(diff),
        "starting_files": estimate_tokens("\n".join(starting_contents)),
        "precedent_cards": (
            estimate_tokens(_precedent_cards_payload(precedent_cards))
            if precedent_cards
            else 0
        ),
        "memory": (
            estimate_tokens(json.dumps(memory, ensure_ascii=False, sort_keys=True))
            if memory
            else 0
        ),
    }


def _keywords_for(paths: list[str]) -> set[str]:
    """Сформировать множество ключевых слов из путей файлов для ранжирования прецедентов."""
    keywords: set[str] = set()
    for raw_path in paths:
        normalized: str = raw_path.replace("\\", "/")
        while normalized.startswith("./"):
            normalized = normalized[2:]
        normalized = normalized.lstrip("/")
        if normalized.startswith("docs/adr/"):
            continue
        stem: str = normalized.rsplit("/", 1)[-1].split(".")[0]
        keywords.update(
            part
            for part in re.split(r"[_\-]+", stem)
            if len(part) > 2 and part.casefold() != "adr" and not part.isdigit()
        )
    return keywords


def build_standards(repo: Path) -> StandardsSlot:
    try:
        config, resolved, report = load_and_validate_catalog(repo)
    except (StandardsError, OSError, UnicodeError) as exc:
        raise ContextPackageError(
            str(exc), remedy="check the local standards catalog"
        ) from exc
    if report.errors:
        issue = report.errors[0]
        location = f"{issue.path}: " if issue.path else ""
        raise ContextPackageError(
            f"{location}{issue.message}", remedy="fix the standards catalog"
        )
    selected = {}
    removable = []
    tokens = 0
    audiences: dict[str, list[str]] = {}
    for item in sorted(resolved, key=lambda d: (TIER_ORDER[d.tier], d.id)):
        if TIER_ORDER[item.tier] > TIER_ORDER[config.scale_profile]:
            continue
        if "any" not in item.languages and not set(config.languages).intersection(
            item.languages
        ):
            continue
        if item.technologies and not active_technologies(config).intersection(
            item.technologies
        ):
            continue
        cost = estimate_tokens(item.effective_markdown)
        tokens += cost
        if item.local_document is None:
            removable.append((item.id, cost))
        selected[item.id] = {
            "effective_markdown": item.effective_markdown,
            "effective_sha256": item.effective_sha256,
        }
        for role in item.audience:
            audiences.setdefault(role, []).append(item.id)
    if not selected:
        return {}
    excluded = []
    limit = config.context_package.max_tokens
    while tokens > limit and removable:
        key, cost = removable.pop()
        excluded.append(key)
        del selected[key]
        tokens -= cost
    if tokens > limit:
        raise ContextPackageError(
            f"local standards require {tokens} tokens, exceeding context_package.max_tokens={limit}",
            remedy="shorten local standards or raise the standards token limit",
        )
    return {
        "documents": selected,
        "audiences": {
            role: [key for key in audiences[role] if key in selected]
            for role in sorted(audiences)
        },
        "excluded_ids": excluded,
    }


def project_standards(slot: StandardsSlot, role: str) -> StandardsSlot:
    if not slot:
        return {}
    documents = slot.get("documents", {})
    ids = slot.get("audiences", {}).get(role, [])
    return {
        "documents": {key: documents[key] for key in ids if key in documents},
        "excluded_ids": list(slot.get("excluded_ids", [])),
    }


@dataclass(frozen=True)
class _RepoMapStage:
    """Этап 1 конвейера: загруженная политика, diff-статусы, валидированный Repo Map и графы."""

    policy: RepoMapPolicy
    changed: list[tuple[str, str]]
    required: list[str]
    kept_seeds: list[str]
    truncated_seeds: list[str]
    payload: dict[str, object]
    files: list[str]
    files_set: set[str]
    signatures_by_path: dict[str, list[str]]
    import_graph: dict[str, set[str]]
    imported_by: dict[str, set[str]]
    reference_graph: dict[str, set[str]]
    referenced_by: dict[str, set[str]]
    low_graph: dict[str, set[str]]
    parser: str
    parser_provenance: dict[str, object]
    diff: str


@dataclass(frozen=True)
class _NavigationStage:
    """Этап 2 конвейера: начальные файлы, ограниченный граф символов, map_selection и тесты."""

    starting_files: list[StartingFile]
    starting_paths: list[str]
    symbol_graph: dict[str, dict[str, list[str]]]
    map_selection: dict[str, object]
    related_tests: list[str]


@dataclass(frozen=True)
class _BudgetedPayload:
    """Этап 4 конвейера: финализированные файлы, карточки прецедентов, память, хэши и метрики."""

    starting_files: list[StartingFile]
    precedent_cards: list[PrecedentCard]
    file_hashes: dict[str, str]
    memory: dict[str, object]
    standards: StandardsSlot
    size_bytes: int
    estimated_tokens: int


def _validate_package_limits(
    *,
    min_starting_files: int,
    max_starting_files: int,
    max_precedent_cards: int | None,
    precedent_cards_max_tokens: int | None,
) -> None:
    if min_starting_files < 1 or max_starting_files < min_starting_files:
        raise ContextPackageError(
            "min_starting_files must be >=1 and <= max_starting_files",
            remedy=f"set min_starting_files>=1 and max_starting_files>=min_starting_files (got min={min_starting_files}, max={max_starting_files})",
        )
    if max_precedent_cards is not None and max_precedent_cards < 0:
        raise ContextPackageError(
            f"max_precedent_cards must be >= 0 (got {max_precedent_cards})",
            remedy="set max_precedent_cards>=0 or omit it",
        )
    if precedent_cards_max_tokens is not None and precedent_cards_max_tokens < 0:
        raise ContextPackageError(
            f"precedent_cards_max_tokens must be >= 0 (got {precedent_cards_max_tokens})",
            remedy="set precedent_cards_max_tokens>=0 or omit it",
        )


def _invert_graph(graph: dict[str, set[str]]) -> dict[str, set[str]]:
    inverted: dict[str, set[str]] = {path: set() for path in graph}
    for path, targets in graph.items():
        for target in targets:
            inverted.setdefault(target, set()).add(path)
    return inverted


def _load_repo_map_stage(
    repository: Path,
    base_commit: str,
    candidate_commit: str,
    *,
    max_starting_files: int,
    seed_paths: list[str] | None,
    required_paths: list[str] | None,
) -> _RepoMapStage:
    policy = _load_repo_map_policy(repository)
    changed = _changed_files(repository, base_commit, candidate_commit)
    required = list(dict.fromkeys(required_paths or []))
    if len(required) > max_starting_files:
        raise ContextPackageError(
            f"{len(required)} explicit starting files exceed max_starting_files={max_starting_files}",
            fmea=FmeaId.CONTEXT_PACKAGE_BUDGET_EXCEEDED,
        )
    requested_seeds = list(dict.fromkeys([*required, *(seed_paths or [])]))
    kept_seeds = requested_seeds[:max_starting_files]
    truncated_seeds = requested_seeds[max_starting_files:]
    repo_map_seeds = sorted({path for path, _ in changed}) or kept_seeds
    repo_map_seeds = list(dict.fromkeys([*repo_map_seeds, *required]))
    payload = _run_repo_map(repository, candidate_commit, repo_map_seeds)
    files, signatures_by_path = _parse_repo_map_files(payload)
    files_set = set(files)
    unavailable = set(required) - files_set
    if unavailable:
        raise ContextPackageError(
            "explicit starting file is unavailable at the pinned snapshot or excluded by policy: "
            + ", ".join(sorted(unavailable)),
            remedy="select existing tracked read inputs permitted by the repository map policy",
        )
    import_graph, reference_graph, low_graph = _import_and_reference_graphs(
        payload, files
    )
    parser_provenance = _parser_provenance_from_repo_map(payload)
    parser = cast(str, parser_provenance["parser"])
    diff_paths = sorted({path for path, _ in changed} & files_set)
    diff = _redact_symbols(
        (
            _run_git(
                repository,
                "diff",
                "--no-color",
                base_commit,
                candidate_commit,
                "--",
                *diff_paths,
            )
            if diff_paths
            else ""
        ),
        policy.redact_symbols,
    )
    return _RepoMapStage(
        policy=policy,
        changed=changed,
        required=required,
        kept_seeds=kept_seeds,
        truncated_seeds=truncated_seeds,
        payload=payload,
        files=files,
        files_set=files_set,
        signatures_by_path=signatures_by_path,
        import_graph=import_graph,
        imported_by=_invert_graph(import_graph),
        reference_graph=reference_graph,
        referenced_by=_invert_graph(reference_graph),
        low_graph=low_graph,
        parser=parser,
        parser_provenance=parser_provenance,
        diff=diff,
    )


def _build_navigation_stage(
    repository: Path,
    candidate_commit: str,
    stage: _RepoMapStage,
    *,
    symbol_graph_depth: int,
    min_starting_files: int,
    max_starting_files: int,
    max_related_tests: int | None,
    max_package_tokens: int | None,
    memory_max_tokens: int,
    seed_paths: list[str] | None,
) -> _NavigationStage:
    available_changed = [
        entry for entry in stage.changed if entry[0] in stage.files_set
    ]
    if available_changed:
        candidate_paths_for_size: set[str] = {
            *(path for path, _ in available_changed),
            *stage.required,
        }
        for path in list(candidate_paths_for_size):
            candidate_paths_for_size.update(
                target
                for target in stage.import_graph.get(path, ())
                if target in stage.files_set
            )
            candidate_paths_for_size.update(
                source
                for source in stage.imported_by.get(path, ())
                if source in stage.files_set
            )
        file_sizes = _blob_sizes(
            repository,
            candidate_commit,
            sorted(candidate_paths_for_size & stage.files_set),
        )
        starting_files: list[StartingFile] = _select_starting_files(
            available_changed,
            stage.import_graph,
            stage.imported_by,
            min_files=min_starting_files,
            max_files=max_starting_files,
            required=stage.required,
            file_sizes=file_sizes,
        )
    else:
        requested = [path for path in stage.kept_seeds if path in stage.files]
        if not requested:
            requested = [
                path for path in ("AGENTS.md", "README.md") if path in stage.files
            ]
        if not requested:
            requested = list(stage.files)
        requested = list(dict.fromkeys(requested))
        required_set = set(stage.required)
        static_sizes = _blob_sizes(repository, candidate_commit, requested)
        static_scores: dict[str, int] = {
            path: score_starting_file(
                path,
                is_required=path in required_set,
                graph_degree=len(stage.import_graph.get(path, ()))
                + len(stage.imported_by.get(path, ())),
                file_bytes=static_sizes.get(path),
            )
            for path in requested
        }
        if len(requested) > max_starting_files:
            requested = [
                *(path for path in requested if path in required_set),
                *sorted(
                    (path for path in requested if path not in required_set),
                    key=lambda path: (-static_scores[path], path),
                ),
            ][:max_starting_files]
        if len(requested) < min_starting_files:
            raise ContextPackageError(
                f"only {len(requested)} static starting file(s) available but min_starting_files={min_starting_files}",
                fmea=FmeaId.CONTEXT_PACKAGE_STARTING_FILES_SHORT,
            )
        starting_files = [
            StartingFile(
                path=path,
                reason="role preflight seed at pinned snapshot",
                utility_score=static_scores[path],
            )
            for path in requested
        ]
    starting_paths = [item.path for item in starting_files]

    symbol_graph = _bounded_symbol_graph(
        stage.import_graph,
        stage.imported_by,
        stage.reference_graph,
        stage.referenced_by,
        starting_paths,
        symbol_graph_depth,
    )
    changed_paths = {path for path, _ in stage.changed}
    dependency_paths = sorted(
        {
            target
            for path in changed_paths
            for target in stage.import_graph.get(path, set())
            # `target in stage.files_set` keeps this on the same policy-approved slice as `diff`.
            if target not in changed_paths and target in stage.files_set
        }
    )
    # Only read blobs for dependencies whose signatures are missing from Repo Map.
    fallback_dep_paths = [
        path for path in dependency_paths if not stage.signatures_by_path.get(path)
    ]
    raw_dep_blobs = _read_files(repository, candidate_commit, fallback_dep_paths)
    dependency_files = {
        path: _redact_symbols(raw_dep_blobs[path], stage.policy.redact_symbols)
        for path in fallback_dep_paths
    }
    direct_context = _dependency_context(
        stage.import_graph,
        sorted(changed_paths),
        dependency_files,
        stage.signatures_by_path,
    )
    for path, context in direct_context.items():
        symbol_graph.setdefault(
            path,
            {
                "imports": sorted(stage.import_graph.get(path, ())),
                "imported_by": sorted(stage.imported_by.get(path, ())),
                "references": sorted(stage.reference_graph.get(path, ())),
                "referenced_by": sorted(stage.referenced_by.get(path, ())),
            },
        )["context"] = context
    _mark_low_confidence(symbol_graph, stage.low_graph)
    map_selection = _map_selection(
        repository,
        candidate_commit,
        stage.files_set,
        set(symbol_graph),
        omitted=cast("dict[str, list[str]] | None", stage.payload.get("omitted")),
        repo_map_tokens=cast(int, stage.payload["estimated_tokens"]),
        symbol_graph_depth=symbol_graph_depth,
        memory_max_tokens=memory_max_tokens,
        package_max_tokens=max_package_tokens,
        seed_paths=list(dict.fromkeys(seed_paths or [])),
        seeds_truncated=stage.truncated_seeds,
        policy=stage.policy,
    )
    related_tests = _related_tests(stage.import_graph, stage.files, set(starting_paths))
    if max_related_tests is not None and len(related_tests) > max_related_tests:
        raise ContextPackageError(
            f"related_tests count {len(related_tests)} exceeds max_related_tests={max_related_tests}; "
            "narrow the batch scope or raise context_package_policy.max_related_tests",
            fmea=FmeaId.CONTEXT_PACKAGE_BUDGET_EXCEEDED,
        )
    return _NavigationStage(
        starting_files=starting_files,
        starting_paths=starting_paths,
        symbol_graph=symbol_graph,
        map_selection=map_selection,
        related_tests=related_tests,
    )


def _select_precedent_cards_stage(
    repository: Path,
    candidate_commit: str,
    stage: _RepoMapStage,
    starting_paths: list[str],
    *,
    include_precedent_cards: bool,
    max_precedent_cards: int | None,
    precedent_cards_max_tokens: int | None,
) -> list[PrecedentCard]:
    if (
        not include_precedent_cards
        or max_precedent_cards == 0
        or precedent_cards_max_tokens == 0
    ):
        return []
    keywords = _keywords_for(starting_paths)
    if not keywords:
        return []
    omitted_unreachable: list[str] = cast(
        "dict[str, list[str]]", stage.payload.get("omitted") or {}
    ).get("unreachable", [])
    return _cap_precedent_cards(
        _precedent_cards(
            repository,
            candidate_commit,
            [*stage.files, *omitted_unreachable],
            keywords,
        ),
        max_cards=max_precedent_cards,
        max_tokens=precedent_cards_max_tokens,
    )


def _assemble_budgeted_payload_stage(
    repository: Path,
    candidate_commit: str,
    stage: _RepoMapStage,
    nav: _NavigationStage,
    precedent_cards: list[PrecedentCard],
    *,
    section_index_min_tokens: int | None,
    trim_precedent_cards: bool,
    max_package_size_bytes: int | None,
    max_package_tokens: int | None,
    goal: str,
    definition_of_done: list[str] | None,
    memory: dict[str, object] | None,
    memory_top_k: int,
    memory_max_tokens: int,
) -> _BudgetedPayload:
    redact_patterns = stage.policy.redact_symbols
    included_paths = sorted(set(nav.starting_paths) | set(nav.related_tests))
    raw_contents = _read_files(repository, candidate_commit, included_paths)
    contents = {
        path: _redact_symbols(raw_contents[path], redact_patterns)
        for path in included_paths
    }
    file_hashes = {
        path: hashlib.sha256(content.encode("utf-8")).hexdigest()
        for path, content in contents.items()
    }
    first_by_hash: dict[str, str] = {}
    mirror_of: dict[str, str] = {}
    for path in sorted(contents):
        original = first_by_hash.setdefault(file_hashes[path], path)
        if original != path:
            mirror_of[path] = original

    sections_by_path: dict[str, list[SectionPointer]] = {}
    file_tokens = {path: estimate_tokens(content) for path, content in contents.items()}

    def seed_section_index(path: str, *, min_tokens: int) -> None:
        if path in mirror_of or file_tokens[path] < min_tokens:
            return
        sections = _file_sections(
            path,
            raw_contents[path],
            redacted_text=contents[path],
            redact_patterns=redact_patterns,
        )
        if sections:
            sections_by_path[path] = sections

    if section_index_min_tokens is not None:
        for path in nav.starting_paths:
            seed_section_index(path, min_tokens=section_index_min_tokens)

    added_paths = {path for path, status in stage.changed if status == "added"}
    static_parts = [
        stage.diff,
        json.dumps(nav.symbol_graph, ensure_ascii=False, sort_keys=True),
    ]
    cards = list(precedent_cards)

    def rendered_starting_contents() -> list[str]:
        return [
            _sections_payload(sections_by_path[path])
            if path in sections_by_path
            else contents[path]
            for path in sorted(contents)
            if path not in added_paths and path not in mirror_of
        ]

    standards = build_standards(repository)

    def render_payload(section: dict[str, object]) -> str:
        return "\n".join(
            [
                json.dumps(
                    {
                        "goal": goal,
                        "definition_of_done": definition_of_done or [],
                        "memory": section,
                        **({"standards": standards} if standards else {}),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                *static_parts,
                _precedent_cards_payload(cards),
                *rendered_starting_contents(),
            ]
        )

    def within_budget(payload: str) -> bool:
        return (
            max_package_tokens is None or estimate_tokens(payload) <= max_package_tokens
        ) and (
            max_package_size_bytes is None
            or len(payload.encode("utf-8")) <= max_package_size_bytes
        )

    frozen_memory: dict[str, object] = {**memory, "pointers": []} if memory else {}
    if section_index_min_tokens is not None:
        for path in sorted(
            (
                path
                for path in nav.starting_paths
                if path not in sections_by_path and path not in added_paths
            ),
            key=lambda path: -file_tokens[path],
        ):
            if within_budget(render_payload(frozen_memory)):
                break
            seed_section_index(path, min_tokens=0)
    if trim_precedent_cards:
        while cards and not within_budget(render_payload(frozen_memory)):
            cards.pop()

    starting_files = [
        replace(
            item,
            reason=f"{item.reason}; byte-identical mirror of {mirror_of[item.path]} -- "
            "read one copy and keep both identical",
        )
        if item.path in mirror_of
        else replace(
            item,
            reason=f"{item.reason}; section index -- read only the line ranges the task needs",
            sections=sections_by_path[item.path],
        )
        if item.path in sections_by_path
        else item
        for item in nav.starting_files
    ]

    if memory:

        def memory_fits(pointers: list[dict[str, object]]) -> bool:
            section = {**frozen_memory, "pointers": pointers}
            if (
                estimate_tokens(json.dumps(section, ensure_ascii=False, sort_keys=True))
                > memory_max_tokens
            ):
                return False
            return within_budget(render_payload(section))

        frozen_memory["pointers"] = select_pointers(
            cast(list[dict[str, object]], memory.get("pointers", [])),
            top_k=memory_top_k,
            per_type_quota=min(memory_top_k, 2),
            fits=memory_fits,
        )
        memory_tokens = estimate_tokens(
            json.dumps(frozen_memory, ensure_ascii=False, sort_keys=True)
        )
        if memory_tokens > memory_max_tokens:
            raise ContextPackageError(
                f"memory section estimate {memory_tokens} tokens exceeds memory_max_tokens={memory_max_tokens}",
                fmea=FmeaId.CONTEXT_PACKAGE_BUDGET_EXCEEDED,
            )

    payload_text = render_payload(frozen_memory)
    size_bytes = len(payload_text.encode("utf-8"))
    estimated_tokens = estimate_tokens(payload_text)
    if max_package_size_bytes is not None and size_bytes > max_package_size_bytes:
        raise ContextPackageError(
            f"context package size {size_bytes} bytes exceeds max_package_size_bytes={max_package_size_bytes}",
            fmea=FmeaId.CONTEXT_PACKAGE_BUDGET_EXCEEDED,
        )
    if max_package_tokens is not None and estimated_tokens > max_package_tokens:
        breakdown = _section_token_breakdown(
            diff=stage.diff,
            starting_contents=rendered_starting_contents(),
            precedent_cards=cards,
            memory=frozen_memory,
        )
        breakdown_text = (
            f"sections: diff={breakdown['diff']}, "
            f"starting_files={breakdown['starting_files']}, "
            f"precedent_cards={breakdown['precedent_cards']} ({len(cards)} cards), "
            f"memory={breakdown['memory']}"
        )
        cards_tokens = breakdown["precedent_cards"]
        other_max = max(
            breakdown["diff"],
            breakdown["starting_files"],
            breakdown["memory"],
        )
        cards_dominant = bool(cards) and (
            cards_tokens >= other_max or cards_tokens * 2 > estimated_tokens
        )
        raise ContextPackageError(
            f"context package estimate {estimated_tokens} tokens exceeds "
            f"max_package_tokens={max_package_tokens} ({breakdown_text})",
            fmea=(
                FmeaId.CONTEXT_PACKAGE_PRECEDENT_CARDS_UNBOUNDED
                if cards_dominant
                else FmeaId.CONTEXT_PACKAGE_BUDGET_EXCEEDED
            ),
        )
    return _BudgetedPayload(
        starting_files=starting_files,
        precedent_cards=cards,
        file_hashes=file_hashes,
        memory=frozen_memory,
        standards=standards,
        size_bytes=size_bytes,
        estimated_tokens=estimated_tokens,
    )


def build_context_package(
    repository: Path,
    base_commit: str,
    candidate_commit: str,
    *,
    symbol_graph_depth: int = 2,
    min_starting_files: int = 5,
    max_starting_files: int = 30,
    max_package_size_bytes: int | None = None,
    max_package_tokens: int | None = 80_000,
    max_related_tests: int | None = None,
    seed_paths: list[str] | None = None,
    required_paths: list[str] | None = None,
    section_index_min_tokens: int | None = None,
    include_precedent_cards: bool = True,
    max_precedent_cards: int | None = 5,
    precedent_cards_max_tokens: int | None = 10_000,
    trim_precedent_cards: bool = True,
    goal: str = "",
    definition_of_done: list[str] | None = None,
    memory: dict[str, object] | None = None,
    memory_top_k: int = 5,
    memory_max_tokens: int = 1000,
) -> ContextPackage:
    """Собрать неизменяемый Context Package для пары коммитов `base_commit`..`candidate_commit`.

    Считывает состояние репозитория только через историю Git (`git cat-file --batch`/`git diff`/
    `git ls-tree`) и прямой in-process вызов `repo_map.build_map(...)`.
    """
    _validate_package_limits(
        min_starting_files=min_starting_files,
        max_starting_files=max_starting_files,
        max_precedent_cards=max_precedent_cards,
        precedent_cards_max_tokens=precedent_cards_max_tokens,
    )
    stage = _load_repo_map_stage(
        repository,
        base_commit,
        candidate_commit,
        max_starting_files=max_starting_files,
        seed_paths=seed_paths,
        required_paths=required_paths,
    )
    nav = _build_navigation_stage(
        repository,
        candidate_commit,
        stage,
        symbol_graph_depth=symbol_graph_depth,
        min_starting_files=min_starting_files,
        max_starting_files=max_starting_files,
        max_related_tests=max_related_tests,
        max_package_tokens=max_package_tokens,
        memory_max_tokens=memory_max_tokens,
        seed_paths=seed_paths,
    )
    precedent_cards = _select_precedent_cards_stage(
        repository,
        candidate_commit,
        stage,
        nav.starting_paths,
        include_precedent_cards=include_precedent_cards,
        max_precedent_cards=max_precedent_cards,
        precedent_cards_max_tokens=precedent_cards_max_tokens,
    )
    budgeted = _assemble_budgeted_payload_stage(
        repository,
        candidate_commit,
        stage,
        nav,
        precedent_cards,
        section_index_min_tokens=section_index_min_tokens,
        trim_precedent_cards=trim_precedent_cards,
        max_package_size_bytes=max_package_size_bytes,
        max_package_tokens=max_package_tokens,
        goal=goal,
        definition_of_done=definition_of_done,
        memory=memory,
        memory_top_k=memory_top_k,
        memory_max_tokens=memory_max_tokens,
    )
    return ContextPackage(
        base_commit=base_commit,
        candidate_commit=candidate_commit,
        diff=stage.diff,
        starting_files=budgeted.starting_files,
        symbol_graph=nav.symbol_graph,
        related_tests=nav.related_tests,
        precedent_cards=budgeted.precedent_cards,
        file_hashes=budgeted.file_hashes,
        size_bytes=budgeted.size_bytes,
        estimated_tokens=budgeted.estimated_tokens,
        schema_version=5,
        goal=goal,
        definition_of_done=list(definition_of_done or []),
        memory=budgeted.memory,
        standards=budgeted.standards,
        parser=stage.parser,
        parser_provenance=stage.parser_provenance,
        token_estimator_version=TOKEN_ESTIMATOR_VERSION,
        map_selection=nav.map_selection,
    )
