#!/usr/bin/env python3
"""Поведенческие hooks ChangeImpact (ADR 0024, раздел 2a; issue #802).

- `impact-first-touch` предупреждает о касании рискованного пути, влияние которого ChangeImpact не
  вычисляет по графу (конфиг сборки и проверок, capabilities, skills);
- `sensitive-path-recheck` предупреждает о правке чувствительного пути (манифест, CI, миграции, auth,
  права доступа, hooks);
- `targeted-check-reminder` ведёт журнал касаний операции, а в конце хода напоминает отчитать
  targeted-проверки brief, если файлы менялись после отчёта.

Правила совещательные: действие они не запрещают. Подсказку перед правкой получает модель, в конце
хода — человек. Патч `apply_patch` проверяется по каждому пути, включая цель Move. Hook не читает
ledger, brief и отчёты coordinator-а, не запускает тесты, make и git: он читает событие и делает stat
файлов.

Журнал касаний и уже сказанное хранит `notices.py`. Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import os
import re
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Dict, List, NamedTuple, Optional, Tuple

if TYPE_CHECKING:
    from harness.project.hooks import adapters, apply_patch_payload, checkouts, notices
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.guard_rules import Finding
    from harness.project.hooks.notices import Notice, Store, StoreFull
else:
    import adapters  # sibling in the installed hooks directory (sys.path[0])
    import apply_patch_payload
    import checkouts
    import notices
    from guard_rules import Finding
    from notices import Notice, Store, StoreFull

# Копия правил harness/repo_map/change_impact.py (path_unknown_code): hook не видит пакет harness.
# tests/core/hooks/test_state.py сверяет копию с источником.
UNKNOWN_BUILD_CONFIG = "build-config-changed"
UNKNOWN_CAPABILITIES = "capabilities-or-skills-changed"
BUILD_CONFIG_NAMES = frozenset({"pyproject.toml", "uv.lock", "Makefile", "conftest.py"})
BUILD_CONFIG_GLOBS = (".github/*", "scripts/verify.py", "scripts/verification/*")
CAPABILITIES_GLOBS = ("harness/CAPABILITIES.json", "skills/*")

# Копия harness/orchestration/hook_policy.py (is_sensitive_path), ADR 0024, раздел 2.
SENSITIVE_NAMES = frozenset(
    {
        "pyproject.toml",
        "uv.lock",
        "poetry.lock",
        "Pipfile",
        "Pipfile.lock",
        "setup.py",
        "setup.cfg",
        "package.json",
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "Cargo.toml",
        "Cargo.lock",
        "rust-toolchain",
        "rust-toolchain.toml",
        "go.mod",
        "go.sum",
        "Gemfile",
        "Gemfile.lock",
        "composer.json",
        "composer.lock",
        "CODEOWNERS",
    }
)
SENSITIVE_NAME_GLOBS = ("requirements*.txt", "constraints*.txt")
SENSITIVE_PATH_GLOBS = (
    ".github/*",
    ".claude/agents/*",
    ".gemini/agents/*",
    ".harness/project.json",
    *adapters.settings_files(),
    *adapters.mcp_files(),
)
SENSITIVE_TOKENS = frozenset(
    {
        "migration",
        "migrations",
        "migrate",
        "alembic",
        "auth",
        "authn",
        "authz",
        "oauth",
        "oauth2",
        "authentication",
        "authorization",
        "permission",
        "permissions",
        "acl",
        "rbac",
    }
)
TOKEN_SEPARATORS = re.compile(r"[._-]")

# Отчёт роли — запись в report_staging_path; задачи и состояние harness — не изменения кода.
REPORT_GLOB = ".harness/.sandboxes/scratch/inbox/*.json"
UNWATCHED_PREFIXES = (".harness/", "docs/tasks/")


class Target(NamedTuple):
    """Путь правки: корень git-checkout, абсолютный путь после realpath и путь от корня (posix)."""

    root: str
    real: str
    rel: str


def _fold(text: str) -> str:
    """Сравнение путей без учёта регистра на Windows, с учётом — на остальных системах."""
    return text.casefold() if os.name == "nt" else text


def _matches(path: str, patterns: Tuple[str, ...]) -> bool:
    return any(fnmatchcase(_fold(path), _fold(pattern)) for pattern in patterns)


def risky_code(rel: str) -> Optional[str]:
    """Код ChangeImpact ``unknown`` рискованного пути или ``None`` (копия ``path_unknown_code``)."""
    name = PurePosixPath(rel).name
    if _fold(name) in {_fold(item) for item in BUILD_CONFIG_NAMES} or _matches(
        rel, BUILD_CONFIG_GLOBS
    ):
        return UNKNOWN_BUILD_CONFIG
    if _matches(rel, CAPABILITIES_GLOBS):
        return UNKNOWN_CAPABILITIES
    return None


def is_sensitive(rel: str) -> bool:
    """Чувствительный ли путь (копия ``hook_policy.is_sensitive_path``)."""
    parts = rel.split("/")
    name = parts[-1]
    if _fold(name) in {_fold(item) for item in SENSITIVE_NAMES} or _matches(
        name, SENSITIVE_NAME_GLOBS
    ):
        return True
    if _matches(rel, SENSITIVE_PATH_GLOBS):
        return True
    pieces = [*parts[:-1], PurePosixPath(name).stem]
    return any(
        token.lower() in SENSITIVE_TOKENS
        for piece in pieces
        for token in TOKEN_SEPARATORS.split(piece)
    )


def checkout_path(file_path: str, cwd: str) -> Optional[Target]:
    """Путь правки от ближайшего вверх каталога с ``.git`` (каталог или файл worktree); вне — None."""
    raw = file_path if os.path.isabs(file_path) else os.path.join(cwd, file_path)
    real = os.path.realpath(raw)
    checkout = checkouts.containing(Path(real).parent)
    if checkout is None:
        return None
    return Target(str(checkout), real, Path(real).relative_to(checkout).as_posix())


def targets(event: Event) -> List[Target]:
    """Пути правки внутри git: каждый путь патча `apply_patch` или единственный путь инструмента."""
    if event.tool == "apply_patch":
        operations = apply_patch_payload.operations(event.payload)
        paths = list(dict.fromkeys(apply_patch_payload.targets(operations)))
    else:
        paths = [event.field("file_path") or event.field("notebook_path")]
    found = (checkout_path(path, event.text("cwd")) for path in paths)
    return [target for target in found if target is not None]


def _announce(event: Event, hook_id: str, found: List[Notice]) -> Optional[Finding]:
    """Новые предупреждения одним ответом: модели перед правкой, человеку в конце хода."""
    texts, evidence = [], []
    for notice in found:
        try:
            record = notices.notify(event, hook_id, notice)
        except StoreFull:
            break  # операция заполнена: повторов не отличить, поэтому hook молчит
        if record:
            texts.append(notice.text)
            evidence.append(record)
    if not texts:
        return None
    message = "\n".join(texts)
    before = event.name == "PreToolUse"
    return Finding(
        message,
        context=message if before else "",
        notice="" if before else message,
        evidence="\n".join(evidence),
    )


def impact_first_touch(event: Event) -> Optional[Finding]:
    """Правило hook-а: первое касание рискованного пути за операцию."""
    found = []
    for target in targets(event):
        code = risky_code(target.rel)
        if code is None:
            continue
        text = (
            f"Рискованный путь {target.rel} ({code}): ChangeImpact не вычисляет его влияние по "
            "графу, поэтому review и QA проверяют полный набор. Назовите путь в отчёте и запустите "
            "проверки brief."
        )
        found.append(Notice(text, target.rel, target.rel))
    return _announce(event, "impact-first-touch", found)


def sensitive_path_recheck(event: Event) -> Optional[Finding]:
    """Правило hook-а: каждая новая правка чувствительного пути; повтор той же правки молчит."""
    found = []
    for target in targets(event):
        if not is_sensitive(target.rel):
            continue
        text = (
            f"Чувствительный путь {target.rel} (манифест, CI, миграции, auth, права доступа или "
            "hooks): перепроверьте правку. Под strict review, QA и publish требуют VerificationPlan, "
            "который покрывает этот путь."
        )
        subject = [target.rel, event.tool, event.payload["tool_input"]]
        found.append(Notice(text, subject, target.rel))
    return _announce(event, "sensitive-path-recheck", found)


def _record_touches(event: Event) -> None:
    store = Store(Path(event.root), notices.operation(event))
    for target in targets(event):
        report = fnmatchcase(_fold(target.rel), _fold(REPORT_GLOB))
        record: Dict[str, object] = {
            "path": target.real,
            "root": target.root,
            "rel": target.rel,
            "kind": "report" if report else "touch",
        }
        try:
            store.create(f"t-{notices.digest(target.real)[:32]}.json", record)
        except StoreFull:
            return


def _changes(
    records: List[Dict[str, object]],
) -> Tuple[List[Tuple[str, int, int, str]], List[int]]:
    """(изменённые файлы (путь, mtime_ns, размер, корень), mtime_ns отчётов) по журналу касаний."""
    changes: List[Tuple[str, int, int, str]] = []
    reports: List[int] = []
    for record in records:
        path, rel, root = record.get("path"), record.get("rel"), record.get("root")
        if not (
            isinstance(path, str) and isinstance(rel, str) and isinstance(root, str)
        ):
            continue
        try:
            stat = os.stat(path)
        except OSError:
            continue
        if record.get("kind") == "report":
            reports.append(stat.st_mtime_ns)
        elif not _fold(rel).startswith(UNWATCHED_PREFIXES):
            changes.append((path, stat.st_mtime_ns, stat.st_size, root))
    return changes, reports


def targeted_check_reminder(event: Event) -> Optional[Finding]:
    """Правило hook-а: перед правкой — журнал касаний, в конце хода — напоминание об отчёте."""
    if event.name == "PreToolUse":
        _record_touches(event)
        return None
    if event.payload.get("stop_hook_active") is True:
        return None
    store = Store(Path(event.root), notices.operation(event))
    changes, reports = _changes(store.records("t-"))
    last_report = max(reports) if reports else None
    if not changes or (
        last_report is not None and last_report > max(item[1] for item in changes)
    ):
        return None
    worktrees = ", ".join(sorted({item[3] for item in changes}))
    text = (
        f"После последнего отчёта изменено файлов: {len(changes)} ({worktrees}). Отчитайте "
        "targeted-проверки brief в checks_run: команда и результат каждой."
    )
    # Новое изменение файла или новый отчёт меняют digest и дают новое напоминание.
    state = [sorted(item[:3] for item in changes), last_report]
    return _announce(event, "targeted-check-reminder", [Notice(text, state, worktrees)])
