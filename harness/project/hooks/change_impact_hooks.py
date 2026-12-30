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

Состояние операции лежит в `<проект>/.harness/.sandboxes/hook-events/<operation_id>/`. Только
стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Dict, List, NamedTuple, Optional, Tuple

if TYPE_CHECKING:
    from harness.project.hooks import apply_patch_payload
    from harness.project.hooks.adapters.base import Event
    from harness.project.hooks.guard_rules import Finding
else:
    # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
    sys.dont_write_bytecode = True
    import apply_patch_payload  # sibling in the installed hooks directory (sys.path[0])
    from guard_rules import Finding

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
    ".claude/settings*.json",
    ".claude/hooks/*",
    ".claude/agents/*",
    ".codex/hooks.json",
    ".codex/hooks/*",
    ".codex/config.toml",
    ".gemini/settings.json",
    ".gemini/hooks/*",
    ".gemini/agents/*",
    ".agents/hooks.json",
    ".harness/project.json",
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

STORE_PARTS = (".harness", ".sandboxes", "hook-events")
# Границы хранилища: каталогов операций и записей в одной операции.
MAX_OPERATIONS = 64
MAX_RECORDS = 2048
# Отчёт роли — запись в report_staging_path; задачи и состояние harness — не изменения кода.
REPORT_GLOB = ".harness/.sandboxes/scratch/inbox/*.json"
UNWATCHED_PREFIXES = (".harness/", "docs/tasks/")


class HookInputError(Exception):
    """В событии нет `session_id`: операцию, к которой оно относится, не определить."""


class StoreFull(Exception):
    """Операция достигла `MAX_RECORDS`: новые записи не создаются."""


class Target(NamedTuple):
    """Путь правки: корень git-checkout, абсолютный путь после realpath и путь от корня (posix)."""

    root: str
    real: str
    rel: str


class Notice(NamedTuple):
    """Предупреждение о пути: текст и предмет дедупликации."""

    text: str
    subject: object
    path: str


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


def _sha256(value: object) -> str:
    canonical = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def operation(event: Event) -> str:
    """Идентичность прогона агента: сессия runtime и агент внутри неё (пусто — главный агент)."""
    session = event.text("session_id")
    if not session:
        raise HookInputError("в событии нет строки session_id")
    return _sha256(["hook-operation", session, event.text("agent_id")])[:32]


def checkout_path(file_path: str, cwd: str) -> Optional[Target]:
    """Путь правки от ближайшего вверх каталога с ``.git`` (каталог или файл worktree); вне — None."""
    raw = file_path if os.path.isabs(file_path) else os.path.join(cwd, file_path)
    real = os.path.realpath(raw)
    probe = os.path.dirname(real)
    while True:
        if os.path.exists(os.path.join(probe, ".git")):
            rel = os.path.relpath(real, probe).replace(os.sep, "/")
            return Target(probe, real, rel)
        parent = os.path.dirname(probe)
        if parent == probe:
            return None
        probe = parent


def targets(event: Event) -> List[Target]:
    """Пути правки внутри git: каждый путь патча `apply_patch` или единственный путь инструмента."""
    if event.tool == "apply_patch":
        operations = apply_patch_payload.operations(event.payload)
        paths = list(dict.fromkeys(apply_patch_payload.targets(operations)))
    else:
        paths = [event.field("file_path") or event.field("notebook_path")]
    found = (checkout_path(path, event.text("cwd")) for path in paths)
    return [target for target in found if target is not None]


class Store:
    """Каталог операции: записи создаются через O_EXCL и не меняются, число записей ограничено."""

    def __init__(self, root: Path, operation: str) -> None:
        self.base = root.joinpath(*STORE_PARTS)
        self.directory = self.base / operation

    def _open(self) -> None:
        """Создать каталог операции; при переполнении удалить самые старые операции по mtime."""
        if self.directory.is_dir():
            return
        self.base.mkdir(parents=True, exist_ok=True)
        operations = sorted(
            (entry for entry in self.base.iterdir() if entry.is_dir()),
            key=lambda entry: entry.stat().st_mtime_ns,
        )
        while len(operations) >= MAX_OPERATIONS:
            shutil.rmtree(operations.pop(0), ignore_errors=True)
        self.directory.mkdir(exist_ok=True)

    def create(self, name: str, record: Dict[str, object]) -> bool:
        """Создать запись ``name``; False — запись уже есть. ``StoreFull`` — операция заполнена."""
        self._open()
        if len(os.listdir(self.directory)) >= MAX_RECORDS:
            raise StoreFull(
                f"в операции {self.directory.name} уже {MAX_RECORDS} записей"
            )
        path = self.directory / name
        try:
            descriptor = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            return False
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, sort_keys=True)
        return True

    def records(self, prefix: str) -> List[Dict[str, object]]:
        """Записи операции с префиксом имени; нет каталога — пусто."""
        if not self.directory.is_dir():
            return []
        found: List[Dict[str, object]] = []
        for path in sorted(self.directory.glob(f"{prefix}*.json")):
            record: object = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(record, dict):
                found.append(record)
        return found


def _notify(event: Event, hook_id: str, notice: Notice) -> str:
    """Создать маркер уведомления и evidence-запись; "" — такое уведомление уже было.

    Ключ — (hook_id, событие, digest предмета, операция): повтор того же события молчит, а новый
    digest или новая операция дают новое уведомление. Маркер создаётся через O_EXCL, поэтому из
    параллельных вызовов уведомляет ровно один. Результат — путь evidence от корня проекта.
    """
    digest = _sha256(notice.subject)
    agent = operation(event)
    name = f"n-{_sha256([hook_id, event.name, digest, agent])[:32]}.json"
    record: Dict[str, object] = {
        "hook_id": hook_id,
        "event": event.name,
        "path": notice.path,
        "subject_digest": digest,
        "operation_id": agent,
        "session_id": event.text("session_id"),
        "agent_id": event.text("agent_id"),
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    root = Path(event.root)
    store = Store(root, agent)
    if not store.create(name, record):
        return ""
    return (store.directory / name).relative_to(root).as_posix()


def _announce(event: Event, hook_id: str, notices: List[Notice]) -> Optional[Finding]:
    """Новые предупреждения одним ответом: модели перед правкой, человеку в конце хода."""
    texts, evidence = [], []
    for notice in notices:
        try:
            record = _notify(event, hook_id, notice)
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
    notices = []
    for target in targets(event):
        code = risky_code(target.rel)
        if code is None:
            continue
        text = (
            f"Рискованный путь {target.rel} ({code}): ChangeImpact не вычисляет его влияние по "
            "графу, поэтому review и QA проверяют полный набор. Назовите путь в отчёте и запустите "
            "проверки brief."
        )
        notices.append(Notice(text, target.rel, target.rel))
    return _announce(event, "impact-first-touch", notices)


def sensitive_path_recheck(event: Event) -> Optional[Finding]:
    """Правило hook-а: каждая новая правка чувствительного пути; повтор той же правки молчит."""
    notices = []
    for target in targets(event):
        if not is_sensitive(target.rel):
            continue
        text = (
            f"Чувствительный путь {target.rel} (манифест, CI, миграции, auth, права доступа или "
            "hooks): перепроверьте правку. Под strict review, QA и publish требуют VerificationPlan, "
            "который покрывает этот путь."
        )
        subject = [target.rel, event.tool, event.payload["tool_input"]]
        notices.append(Notice(text, subject, target.rel))
    return _announce(event, "sensitive-path-recheck", notices)


def _record_touches(event: Event) -> None:
    store = Store(Path(event.root), operation(event))
    for target in targets(event):
        report = fnmatchcase(_fold(target.rel), _fold(REPORT_GLOB))
        record: Dict[str, object] = {
            "path": target.real,
            "root": target.root,
            "rel": target.rel,
            "kind": "report" if report else "touch",
        }
        try:
            store.create(f"t-{_sha256(target.real)[:32]}.json", record)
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
    store = Store(Path(event.root), operation(event))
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
