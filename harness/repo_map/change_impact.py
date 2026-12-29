"""ChangeImpact: затронутые модули и тесты по diff `base..candidate` и графу импортов Repo Map.

Функция строит граф в процессе через `ParserBackend.parse` и `graph.build_graph`, а не через CLI
Repo Map с бюджетом токенов: отсечение по бюджету потеряло бы тесты. Результат — `ImpactSet` по
ADR 0023, раздел 1. Всё, чего граф не видит, попадает в `unknown`, и вызывающий расширяет выбор до
полного набора, а не сужает его.
"""

from __future__ import annotations

import fnmatch
import re
import sys
import tomllib
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from harness.repo_map.backend import BundleParserBackend, ParseOutcome, ParserBackend
from harness.repo_map.bundle_worker import FileFacts
from harness.repo_map.git_source import (
    ChangedPath as ChangedPath,
    blob_contents,
    diff_name_status,
    tracked_paths,
)
from harness.repo_map.graph import ImportGap, build_graph
from harness.repo_map.policy import (
    DEFAULT_BUILD_CONFIG_GLOBS,
    DEFAULT_BUILD_CONFIG_NAMES,
    DEFAULT_CAPABILITIES_GLOBS,
    RepoMapPolicy,
    matches,
    path_allowed,
)

# Причины `unknown`; вызывающий код ветвится по ним, поэтому это закрытый список.
UNKNOWN_BUILD_CONFIG = "build-config-changed"
UNKNOWN_CAPABILITIES = "capabilities-or-skills-changed"
UNKNOWN_NON_PYTHON = "non-python-file"
UNKNOWN_OUTSIDE_GRAPH = "outside-graph"
UNKNOWN_PARSE_FAILED = "parse-failed"
UNKNOWN_REMOVED_REFERENCED = "removed-module-referenced"
UNKNOWN_DYNAMIC_IMPORT = "dynamic-import"
UNKNOWN_OVER_THRESHOLD = "related-tests-over-threshold"
UNKNOWN_GRAPH_DEGRADED = "graph-degraded"
UNKNOWN_UNSEEN_IMPORTER = "unseen-importer"
UNKNOWN_AMBIGUOUS_IMPORT = "ambiguous-import"
UNKNOWN_UNRESOLVED_IMPORT = "unresolved-import"

# Манифесты и конфиги сборки и проверок: их изменение влияет на каждый тест.
_BUILD_CONFIG_NAMES = DEFAULT_BUILD_CONFIG_NAMES
_BUILD_CONFIG_GLOBS = DEFAULT_BUILD_CONFIG_GLOBS
_CAPABILITIES_GLOBS = DEFAULT_CAPABILITIES_GLOBS
# Признаки динамического импорта в фактах парсера.
_DYNAMIC_IMPORT_MODULES = ("importlib", "runpy", "pkgutil")
_DYNAMIC_IMPORT_NAMES = frozenset({"__import__", "import_module"})


@dataclass(frozen=True)
class UnknownReason:
    """Причина, по которой влияние изменения неизвестно: код, путь (или пустая строка) и пояснение."""

    code: str
    path: str
    detail: str


@dataclass(frozen=True)
class ImpactSet:
    """Влияние изменения: пути diff, затронутые модули, связанные тесты и причины `unknown`."""

    changed: tuple[ChangedPath, ...]
    impacted_modules: tuple[str, ...]
    related_tests: tuple[str, ...]
    unknown: tuple[UnknownReason, ...]

    def to_json(self) -> dict[str, object]:
        """Представление для brief и отчёта."""
        return {
            "changed": [
                {"status": item.status, "path": item.path, "old_path": item.old_path}
                for item in self.changed
            ],
            "impacted_modules": list(self.impacted_modules),
            "related_tests": list(self.related_tests),
            "unknown": [
                {"code": item.code, "path": item.path, "detail": item.detail}
                for item in self.unknown
            ],
        }


@dataclass(frozen=True)
class _Graph:
    """Граф импортов одного коммита: обратные рёбра, факты и статусы разбора Python-файлов.

    `blind` — tracked-файлы Python, чьих импортов граф не видит: их скрывает политика Repo Map либо
    парсер не вернул факты (`too_large`, ошибка разбора). `gaps` — абсолютные импорты разобранных
    файлов, для которых граф не построил ребро.
    """

    importers: dict[str, set[str]]
    facts: dict[str, FileFacts]
    paths: frozenset[str]
    degraded: str | None = None
    blind: tuple[str, ...] = ()
    parsed: ParseOutcome | None = None
    gaps: tuple[ImportGap, ...] = ()


def is_test_path(path: str) -> bool:
    """Тестовый файл Python: `test_*.py` или `*_test.py`; вспомогательные модули тестов — не тесты."""
    name = PurePosixPath(path).name
    return name.endswith(".py") and (
        name.startswith("test_") or name.endswith("_test.py")
    )


def _diff(repo: Path, base: str, candidate: str, timeout: int) -> list[ChangedPath]:
    """Разобрать `git diff -M --name-status -z base candidate` (включая `R` и `C`)."""
    return diff_name_status(repo, base, candidate, timeout, detect_renames=True)


def _graph(
    repo: Path, commit: str, backend: ParserBackend, policy: RepoMapPolicy
) -> _Graph:
    """Граф импортов коммита; деградация парсера или лимит файлов дают `degraded` с причиной."""
    tracked = tracked_paths(repo, commit, policy.timeout_seconds)
    paths = [path for path in tracked if path_allowed(path, policy)]
    if len(paths) > policy.max_files:
        return _Graph(
            {},
            {},
            frozenset(),
            f"{len(paths)} policy-approved files exceed repo_map_policy.max_files={policy.max_files}",
        )
    parsed = backend.parse(commit, paths)
    if not parsed.applied:
        return _Graph({}, {}, frozenset(), parsed.reason)
    gaps: list[ImportGap] = []
    importers = _importers(parsed, policy, gaps)
    blind = sorted(
        {
            path
            for path in tracked
            if path.endswith(".py") and path not in parsed.records
        }
        | {
            path
            for path, record in parsed.records.items()
            if path.endswith(".py") and record["parser_status"] != "ok"
        }
    )
    return _Graph(
        importers,
        parsed.facts,
        frozenset(parsed.records),
        blind=tuple(blind),
        parsed=parsed,
        gaps=tuple(gaps),
    )


def _importers(
    parsed: ParseOutcome,
    policy: RepoMapPolicy,
    import_gaps: list[ImportGap] | None = None,
) -> dict[str, set[str]]:
    """Обратные рёбра импорта: цель — файлы, которые её импортируют."""
    edges = build_graph(
        parsed.records,
        parsed.facts,
        parsed.diagnostics,
        policy,
        parsed.extension_grammars,
        import_gaps,
    )
    importers: dict[str, set[str]] = defaultdict(set)
    for edge in edges:
        if edge["kind"] == "import":
            importers[edge["target"]].add(edge["source"])
    return dict(importers)


def _base_graph(
    repo: Path,
    base: str,
    graph: _Graph,
    changed: list[ChangedPath],
    backend: ParserBackend,
    policy: RepoMapPolicy,
) -> _Graph:
    """Граф импортов `base` без повторного разбора всего репозитория.

    Неизменённый файл одинаков на `base` и в кандидате, поэтому его записи и факты берутся из графа
    кандидата; на `base` разбираются только прежние версии изменённых, удалённых и переименованных
    файлов. Так удаление или переименование не удваивает стоимость графа под lock ledger.
    """
    candidate = graph.parsed
    if candidate is None:
        return _Graph({}, {}, frozenset(), "candidate graph is unavailable")
    new_paths = {item.path for item in changed if item.status != "deleted"}
    old_paths = [
        old
        for item in changed
        if item.status != "added"
        and path_allowed(old := item.old_path or item.path, policy)
    ]
    parsed = backend.parse(base, old_paths)
    if not parsed.applied:
        return _Graph({}, {}, frozenset(), parsed.reason)
    records = {
        path: dict(record)
        for path, record in candidate.records.items()
        if path not in new_paths
    } | parsed.records
    facts = {
        path: record
        for path, record in candidate.facts.items()
        if path not in new_paths
    } | parsed.facts
    merged = ParseOutcome(
        True,
        parsed.reason,
        {},
        records,
        facts,
        list(parsed.diagnostics),
        candidate.extension_grammars,
    )
    return _Graph(_importers(merged, policy), facts, frozenset(records), parsed=merged)


def _module_name(path: str) -> str:
    """Имя, под которым другой файл импортирует модуль: stem файла или имя пакета `__init__.py`."""
    pure = PurePosixPath(path)
    return pure.parent.name if pure.stem == "__init__" else pure.stem


def _unseen_importers(
    repo: Path, commit: str, graph: _Graph, closure: set[str], timeout: int
) -> list[UnknownReason]:
    """Скрытые от графа файлы, которые могут импортировать модуль замыкания.

    Граф не знает их импортов, поэтому файл с именем модуля замыкания в тексте считается возможным
    импортёром: его тесты не попадают в `related_tests`, и вызывающий расширяет выбор до полного.
    Совпадение по слову консервативно: лишнее срабатывание даёт `full`, а не пропущенный тест.
    """
    names = {_module_name(path) for path in closure} - {""}
    if not names or not graph.blind:
        return []
    pattern = re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(names))) + r")\b")
    contents = blob_contents(repo, commit, list(graph.blind), timeout)
    reasons: list[UnknownReason] = []
    for path in graph.blind:
        content = contents.get(path)
        if content is None:
            reasons.append(
                UnknownReason(UNKNOWN_UNSEEN_IMPORTER, path, "content is unreadable")
            )
        elif match := pattern.search(content.decode("utf-8", "replace")):
            reasons.append(
                UnknownReason(
                    UNKNOWN_UNSEEN_IMPORTER,
                    path,
                    f"not in the import graph and names {match.group(0)!r}",
                )
            )
    return reasons


def _import_gap_reasons(graph: _Graph, closure: set[str]) -> list[UnknownReason]:
    """Импорты без ребра, которые могут называть модуль замыкания.

    Неоднозначный импорт даёт `ambiguous-import`, если среди его кандидатов есть модуль замыкания.
    Не найденный импорт даёт `unresolved-import`, если его dotted-имя — окончание пути модуля
    замыкания: под каким-то корнем импорта это имя называет именно этот файл. Имя стандартной
    библиотеки файл проекта не называет. В обоих случаях импортёр не попал в `related_tests`, и
    вызывающий расширяет выбор до полного.
    """
    names: dict[str, str] = {}
    for path in sorted(closure):
        parts = path.removesuffix(".py").removesuffix("/__init__").split("/")
        for start in range(len(parts)):
            names.setdefault(".".join(parts[start:]), path)
    reasons: list[UnknownReason] = []
    for gap in graph.gaps:
        source, module, targets = gap["source"], gap["module"], gap["targets"]
        if source in closure:
            continue
        if targets:
            if closure.intersection(targets):
                reasons.append(
                    UnknownReason(
                        UNKNOWN_AMBIGUOUS_IMPORT,
                        source,
                        f"import {module!r} matches {', '.join(targets)}",
                    )
                )
        elif module in names and module.split(".")[0] not in sys.stdlib_module_names:
            reasons.append(
                UnknownReason(
                    UNKNOWN_UNRESOLVED_IMPORT,
                    source,
                    f"import {module!r} is not in the import graph and may name {names[module]}",
                )
            )
    return reasons


_PATH_DETAILS = {
    UNKNOWN_BUILD_CONFIG: "build or verification config",
    UNKNOWN_CAPABILITIES: "capability catalog or skill",
}


def path_unknown_code(path: str, *, policy: RepoMapPolicy | None = None) -> str | None:
    """Код `unknown`, который следует из одного пути без графа: конфиг сборки или capabilities.

    Правило `non-python-file` сюда не входит. Копию правил держит hook `impact-first-touch`
    (`harness/project/hooks/change_impact_hooks.py`); tests/core/test_change_impact_hooks.py сверяет её.
    """
    build_globs = (
        policy.build_config_globs if policy is not None else _BUILD_CONFIG_GLOBS
    )
    cap_globs = policy.capabilities_globs if policy is not None else _CAPABILITIES_GLOBS
    name = PurePosixPath(path).name
    if name in _BUILD_CONFIG_NAMES or any(
        fnmatch.fnmatchcase(path, pattern) for pattern in build_globs
    ):
        return UNKNOWN_BUILD_CONFIG
    if any(fnmatch.fnmatchcase(path, pattern) for pattern in cap_globs):
        return UNKNOWN_CAPABILITIES
    return None


# Тестовые шаблоны — те же, что `test_path_patterns` оркестрации.
DEFAULT_TEST_GLOBS: tuple[str, ...] = (
    "tests/**",
    "**/tests/**",
    "**/test_*.py",
    "**/*_test.py",
)
# Причины исключения из production-области; закрытый список в порядке проверки.
EXCLUDED_DELETED = "deleted"
EXCLUDED_CONFIG = "config"
EXCLUDED_TEST = "test"
EXCLUDED_FIXTURE = "fixture"
EXCLUDED_PATH = "excluded-path"
_FIXTURE_PARTS = frozenset({"fixtures", "testdata"})


@dataclass(frozen=True)
class ProductionScope:
    """Изменённые production-файлы и исключённые пути с причиной; оба набора отсортированы."""

    files: tuple[str, ...]
    excluded: tuple[tuple[str, str], ...]


def _exclusion_reason(
    item: ChangedPath,
    exclude_paths: tuple[str, ...],
    test_globs: tuple[str, ...],
    policy: RepoMapPolicy | None,
) -> str | None:
    """Причина, по которой путь не production, или `None` для production-файла."""
    path = item.path
    if item.status == "deleted":
        return EXCLUDED_DELETED
    if path_unknown_code(path, policy=policy) is not None:
        return EXCLUDED_CONFIG
    if is_test_path(path) or matches(path, test_globs):
        return EXCLUDED_TEST
    if _FIXTURE_PARTS.intersection(PurePosixPath(path).parts):
        return EXCLUDED_FIXTURE
    if matches(path, exclude_paths):
        return EXCLUDED_PATH
    return None


def production_paths(
    changed: Sequence[ChangedPath],
    *,
    exclude_paths: tuple[str, ...] = (),
    test_globs: tuple[str, ...] = DEFAULT_TEST_GLOBS,
    policy: RepoMapPolicy | None = None,
) -> ProductionScope:
    """Production-файлы из `ImpactSet.changed` для мутационного тестирования (ADR 0054).

    Для переименования и копирования берётся новый путь. Граф импортов не используется: мутации
    идут только в изменённых файлах, а не в их замыкании.
    """
    files: set[str] = set()
    excluded: set[tuple[str, str]] = set()
    for item in changed:
        reason = _exclusion_reason(item, exclude_paths, test_globs, policy)
        if reason is None:
            files.add(item.path)
        else:
            excluded.add((item.path, reason))
    return ProductionScope(tuple(sorted(files)), tuple(sorted(excluded)))


def _config_unknown(
    item: ChangedPath, *, policy: RepoMapPolicy | None = None
) -> list[UnknownReason]:
    """Причины `unknown`, которые следуют из одного лишь пути: конфиги, capabilities, не-Python."""
    reasons: list[UnknownReason] = []
    for path in (item.path, *(p for p in (item.old_path,) if p)):
        code = path_unknown_code(path, policy=policy)
        if code is not None:
            reasons.append(UnknownReason(code, path, _PATH_DETAILS[code]))
        elif not path.endswith(".py"):
            reasons.append(
                UnknownReason(
                    UNKNOWN_NON_PYTHON, path, "not covered by the import graph"
                )
            )
    return reasons


def _closure(seeds: set[str], importers: dict[str, set[str]]) -> set[str]:
    """Обратное транзитивное замыкание: сами seeds и все, кто импортирует их прямо или через цепочку."""
    seen = set(seeds)
    queue = deque(sorted(seeds))
    while queue:
        for importer in sorted(importers.get(queue.popleft(), ())):
            if importer not in seen:
                seen.add(importer)
                queue.append(importer)
    return seen


def _uses_dynamic_import(facts: FileFacts) -> bool:
    """Файл импортирует `importlib`-подобный модуль, `import_module` или вызывает `__import__`."""
    return any(
        imported["module"].split(".")[0] in _DYNAMIC_IMPORT_MODULES
        or _DYNAMIC_IMPORT_NAMES & set(imported["names"])
        for imported in facts["imports"]
    ) or bool(_DYNAMIC_IMPORT_NAMES & set(facts["references"]))


def compute_change_impact(
    repo: Path,
    base: str,
    candidate: str,
    *,
    backend: ParserBackend | None = None,
    policy: RepoMapPolicy | None = None,
    max_related_tests: int | None = None,
) -> ImpactSet:
    """Вычислить `ImpactSet` для diff `base..candidate`.

    `changed` — добавленные, изменённые, удалённые и переименованные пути. `impacted_modules` —
    Python-модули, изменённые или импортирующие изменённые прямо либо транзитивно по рёбрам импорта
    графа кандидата; `related_tests` — тестовые файлы того же замыкания, без отсечения по числу
    изменённых файлов. Удалённый или переименованный модуль, который импортировали на `base`, даёт
    `unknown`, а его импортёры попадают в замыкание. Недоступный парсер даёт `graph-degraded`:
    без графа замыкание пусто, а вызывающий обязан расширить выбор до полного.
    """
    effective_policy = policy or RepoMapPolicy()
    parser = backend or BundleParserBackend(repo, effective_policy)
    changed = _diff(repo, base, candidate, effective_policy.timeout_seconds)
    unknown = [
        reason
        for item in changed
        for reason in _config_unknown(item, policy=effective_policy)
    ]
    graph = _graph(repo, candidate, parser, effective_policy)
    if graph.degraded is not None:
        unknown.append(UnknownReason(UNKNOWN_GRAPH_DEGRADED, "", graph.degraded))
        return ImpactSet(tuple(changed), (), (), _ordered(unknown))
    seeds: set[str] = set()
    for item in changed:
        if not item.path.endswith(".py") or item.status == "deleted":
            continue
        if item.path not in graph.paths:
            unknown.append(
                UnknownReason(
                    UNKNOWN_OUTSIDE_GRAPH, item.path, "excluded by Repo Map policy"
                )
            )
        elif (
            item.path not in graph.facts
            or graph.facts[item.path]["parser_status"] != "ok"
        ):
            unknown.append(
                UnknownReason(
                    UNKNOWN_PARSE_FAILED, item.path, "parser reported no facts"
                )
            )
        else:
            seeds.add(item.path)
    removed = [
        old
        for item in changed
        for old in (
            (item.old_path,)
            if item.status == "renamed"
            else (item.path,)
            if item.status == "deleted"
            else ()
        )
        if old and old.endswith(".py")
    ]
    if removed:
        before = _base_graph(repo, base, graph, changed, parser, effective_policy)
        if before.degraded is not None:
            unknown.append(UnknownReason(UNKNOWN_GRAPH_DEGRADED, "", before.degraded))
        for old in removed:
            referencing = before.importers.get(old, set()) - set(removed)
            if referencing:
                unknown.append(
                    UnknownReason(
                        UNKNOWN_REMOVED_REFERENCED,
                        old,
                        "imported by " + ", ".join(sorted(referencing)),
                    )
                )
                seeds |= referencing & graph.paths
    closure = _closure(seeds, graph.importers)
    unknown.extend(
        _unseen_importers(
            repo, candidate, graph, closure, effective_policy.timeout_seconds
        )
    )
    unknown.extend(_import_gap_reasons(graph, closure))
    for path in sorted(closure):
        facts = graph.facts.get(path)
        if facts is not None and _uses_dynamic_import(facts):
            unknown.append(
                UnknownReason(
                    UNKNOWN_DYNAMIC_IMPORT, path, "module imports dynamically"
                )
            )
    related_tests = tuple(sorted(path for path in closure if is_test_path(path)))
    if max_related_tests is not None and len(related_tests) > max_related_tests:
        unknown.append(
            UnknownReason(
                UNKNOWN_OVER_THRESHOLD,
                "",
                f"{len(related_tests)} related tests exceed the plan threshold {max_related_tests}",
            )
        )
    modules = tuple(sorted(path for path in closure if not is_test_path(path)))
    return ImpactSet(tuple(changed), modules, related_tests, _ordered(unknown))


def _ordered(reasons: list[UnknownReason]) -> tuple[UnknownReason, ...]:
    """Причины без повторов в стабильном порядке."""
    return tuple(
        sorted(set(reasons), key=lambda item: (item.code, item.path, item.detail))
    )


@dataclass(frozen=True)
class RustCrate:
    """A Cargo package found under `crates/<dir>`: its package name and whether it has `src/lib.rs`.

    `toolchain` is the channel its workspace pins in `rust-toolchain(.toml)`, or `None`."""

    package: str
    has_lib: bool
    toolchain: str | None = None


@dataclass(frozen=True)
class CargoTarget:
    """One `cargo test` target of the ticket diff: `lib`, `bins` or a named integration `test`."""

    manifest: str
    package: str
    kind: str
    name: str | None = None
    toolchain: str | None = None

    @property
    def target_id(self) -> str:
        """A stable id such as `state::lib`, `app::bins` or `state::test::qa_evidence`."""
        parts = [self.package, self.kind] + ([self.name] if self.name else [])
        return "::".join(parts)

    def argv(self) -> list[str]:
        """The `cargo test` command line that runs exactly this target.

        The command runs from the repository root, where rustup does not see the workspace's
        `rust-toolchain.toml`, so a pinned channel is passed as `+<channel>` (issue #1437)."""
        pinned = [f"+{self.toolchain}"] if self.toolchain else []
        argv = [
            "cargo",
            *pinned,
            "test",
            "--manifest-path",
            self.manifest,
            "-p",
            self.package,
        ]
        if self.kind == "test":
            return [*argv, "--test", str(self.name)]
        return [*argv, f"--{self.kind}"]


@dataclass(frozen=True)
class TicketDiffSelection:
    """The tests of a ticket's own `base..candidate` diff (ADR 0023): Python modules and cargo targets."""

    python_tests: tuple[str, ...] = ()
    cargo_targets: tuple[CargoTarget, ...] = ()
    changed: tuple[ChangedPath, ...] = ()

    @property
    def empty(self) -> bool:
        """No test is selected; the caller records `no tests in diff` and never widens to full."""
        return not self.python_tests and not self.cargo_targets


# Why a ticket-impact selection widened to full.
WIDEN_QA_SCOPE_FULL = "qa-scope-full"
WIDEN_NO_TESTS = "no-tests-selected"


@dataclass(frozen=True)
class TicketImpactSelection:
    """The `ticket-impact` tests of a bugfix QA (#1539): ticket diff tests plus ChangeImpact tests.

    `widened` holds the reasons the selection widened to a full run (`unknown` codes or
    `WIDEN_*`); it is empty when the selection is scoped."""

    python_tests: tuple[str, ...] = ()
    cargo_targets: tuple[CargoTarget, ...] = ()
    widened: tuple[str, ...] = ()

    @property
    def full(self) -> bool:
        """The selection widened to a full run."""
        return bool(self.widened)


def ticket_impact_selection(
    diff: TicketDiffSelection, impact: ImpactSet, *, full_requested: bool = False
) -> TicketImpactSelection:
    """The union of the ticket diff tests and the ChangeImpact `related_tests`.

    A requested full scope, any `unknown` reason, or an empty union widens it to full."""
    if full_requested:
        return TicketImpactSelection(widened=(WIDEN_QA_SCOPE_FULL,))
    if impact.unknown:
        return TicketImpactSelection(
            widened=tuple(sorted({item.code for item in impact.unknown}))
        )
    python_tests = tuple(sorted(set(diff.python_tests) | set(impact.related_tests)))
    if not python_tests and not diff.cargo_targets:
        return TicketImpactSelection(widened=(WIDEN_NO_TESTS,))
    return TicketImpactSelection(python_tests, diff.cargo_targets)


def _crate_of(path: str) -> tuple[str, str, tuple[str, ...]] | None:
    """Split `<workspace>/crates/<name>/(src|tests)/<rest>` into crate dir, `src` or `tests`, rest."""
    parts = PurePosixPath(path).parts
    if "crates" not in parts:
        return None
    index = parts.index("crates")
    rest = parts[index + 2 :]
    if len(rest) < 2 or rest[0] not in {"src", "tests"}:
        return None
    return "/".join(parts[: index + 2]), rest[0], rest[1:]


def _test_target_name(rest: tuple[str, ...]) -> str | None:
    """The cargo test target of a file under `tests/`: `foo.rs` or `foo/main.rs`; helpers give none."""
    if len(rest) == 1 and rest[0].endswith(".rs"):
        return rest[0][: -len(".rs")]
    if len(rest) == 2 and rest[1] == "main.rs":
        return rest[0]
    return None


def select_ticket_diff_tests(
    changes: Sequence[ChangedPath], crates: Mapping[str, RustCrate]
) -> TicketDiffSelection:
    """The tests selected by a name-status diff alone; `crates` maps a crate dir to its package.

    An added, modified or renamed (to its new path) Python test module is selected. A Rust
    `tests/foo.rs` (or `tests/foo/main.rs`) gives `--test foo`, and any `src/**` file gives the
    crate's unit tests: `--lib`, or `--bins` for a crate without `src/lib.rs`. Deleted files,
    helpers, fixtures and files of unknown crates add nothing, and nothing widens the selection.
    """
    python_tests: set[str] = set()
    targets: dict[str, CargoTarget] = {}
    for item in changes:
        if item.status == "deleted":
            continue
        if is_test_path(item.path):
            python_tests.add(item.path)
            continue
        located = _crate_of(item.path)
        if located is None or located[0] not in crates:
            continue
        crate_dir, area, rest = located
        crate = crates[crate_dir]
        manifest = str(PurePosixPath(crate_dir).parent.parent / "Cargo.toml")
        if area == "src":
            target = CargoTarget(
                manifest,
                crate.package,
                "lib" if crate.has_lib else "bins",
                toolchain=crate.toolchain,
            )
        elif (name := _test_target_name(rest)) is not None:
            target = CargoTarget(
                manifest, crate.package, "test", name, toolchain=crate.toolchain
            )
        else:
            continue
        targets[target.target_id] = target
    return TicketDiffSelection(
        tuple(sorted(python_tests)),
        tuple(targets[key] for key in sorted(targets)),
        tuple(changes),
    )


def ticket_diff_selection(
    repo: Path, base: str, candidate: str, *, policy: RepoMapPolicy | None = None
) -> TicketDiffSelection:
    """The `TicketDiffSelection` of `git diff base..candidate`; each crate is read from `candidate`."""
    timeout = (policy or RepoMapPolicy()).timeout_seconds
    return _selection_of(
        repo, candidate, _diff(repo, base, candidate, timeout), timeout
    )


def expected_diff_selection(
    repo: Path,
    base: str,
    snapshot: str,
    expected_files: Sequence[str],
    *,
    policy: RepoMapPolicy | None = None,
) -> TicketDiffSelection:
    """The `TicketDiffSelection` of the diff a first developer is expected to make (issue #1292).

    That diff is `git diff base..snapshot` (commits a superseding batch inherits) plus the batch's
    `expected_files`, each counted as modified unless the diff already lists it. Each crate is
    read from `snapshot`.
    """
    timeout = (policy or RepoMapPolicy()).timeout_seconds
    changed = _diff(repo, base, snapshot, timeout)
    listed = {item.path for item in changed}
    changed += [
        ChangedPath("modified", path) for path in expected_files if path not in listed
    ]
    return _selection_of(
        repo,
        snapshot,
        sorted(changed, key=lambda item: (item.path, item.status)),
        timeout,
    )


def _selection_of(
    repo: Path, commit: str, changed: list[ChangedPath], timeout: int
) -> TicketDiffSelection:
    """The tests a name-status list selects; each Rust crate's manifest is read from `commit`."""
    dirs = sorted(
        {
            located[0]
            for item in changed
            if item.status != "deleted" and (located := _crate_of(item.path))
        }
    )
    paths = [f"{name}/{leaf}" for name in dirs for leaf in ("Cargo.toml", "src/lib.rs")]
    workspaces = {name: _workspace_of(name) for name in dirs}
    toolchain_files = [
        _joined(workspace, leaf)
        for workspace in sorted(set(workspaces.values()))
        for leaf in TOOLCHAIN_FILES
    ]
    contents = blob_contents(
        repo, commit, [*paths, *toolchain_files, "pyproject.toml"], timeout
    )
    crates: dict[str, RustCrate] = {}
    for name in dirs:
        package = _package_name(contents.get(f"{name}/Cargo.toml"))
        if package is not None:
            crates[name] = RustCrate(
                package,
                contents.get(f"{name}/src/lib.rs") is not None,
                _pinned_channel(contents, workspaces[name]),
            )
    selection = select_ticket_diff_tests(changed, crates)
    roots = pytest_testpaths(contents.get("pyproject.toml"))
    if roots is None:
        return selection
    return TicketDiffSelection(
        tuple(path for path in selection.python_tests if under_testpaths(path, roots)),
        selection.cargo_targets,
        selection.changed,
    )


def pytest_testpaths(pyproject: bytes | None) -> tuple[str, ...] | None:
    """`tool.pytest.ini_options.testpaths` of a `pyproject.toml`, or `None` when it sets none.

    A test module outside these roots belongs to another runner (an e2e suite, a tool's own
    tests): handed to the project's pytest stage it ends in exit code 4 before any test runs
    (issue #1330, FMEA `verification-plan-path-rejected`)."""
    if pyproject is None:
        return None
    try:
        data = tomllib.loads(pyproject.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None
    options = data.get("tool", {}).get("pytest", {}).get("ini_options", {})
    roots = options.get("testpaths") if isinstance(options, dict) else None
    if (
        not isinstance(roots, list)
        or not roots
        or not all(isinstance(r, str) for r in roots)
    ):
        return None
    return tuple(root.strip("/") for root in roots)


def under_testpaths(path: str, roots: Sequence[str]) -> bool:
    """Whether `path` lies inside one of the pytest `testpaths` roots (`.` is the whole tree)."""
    return any(
        root in ("", ".") or path == root or path.startswith(f"{root}/")
        for root in roots
    )


# rustup's order: the legacy `rust-toolchain` file wins over `rust-toolchain.toml`.
TOOLCHAIN_FILES = ("rust-toolchain", "rust-toolchain.toml")


def _workspace_of(crate_dir: str) -> str:
    """The workspace directory of `<workspace>/crates/<name>`; `""` is the repository root."""
    return str(PurePosixPath(crate_dir).parent.parent).removeprefix(".")


def _joined(directory: str, leaf: str) -> str:
    return f"{directory}/{leaf}" if directory else leaf


def _pinned_channel(contents: Mapping[str, bytes | None], workspace: str) -> str | None:
    """The channel a workspace's `rust-toolchain(.toml)` pins, or `None` without one.

    A file at the repository root needs no pin: rustup already reads it there."""
    if not workspace:
        return None
    for leaf in TOOLCHAIN_FILES:
        data = contents.get(_joined(workspace, leaf))
        if data is not None:
            return _toolchain_channel(data)
    return None


def _toolchain_channel(data: bytes) -> str | None:
    """`toolchain.channel` of a TOML toolchain file, or the single line of a legacy plain file."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    try:
        toolchain = tomllib.loads(text).get("toolchain")
    except tomllib.TOMLDecodeError:
        lines = text.split()
        return lines[0] if len(lines) == 1 else None
    channel = toolchain.get("channel") if isinstance(toolchain, dict) else None
    return channel if isinstance(channel, str) and channel else None


def _package_name(manifest: bytes | None) -> str | None:
    """`package.name` of a Cargo manifest, or `None` for a missing or unparsable manifest."""
    if manifest is None:
        return None
    try:
        name = tomllib.loads(manifest.decode("utf-8")).get("package", {}).get("name")
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None
    return name if isinstance(name, str) and name else None
