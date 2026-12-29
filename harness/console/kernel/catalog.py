"""Каталог команд консоли: декларативные структуры данных стандартной библиотеки, описывающие
каждую команду разделов консоли — отображаемый заголовок, эквивалентные аргументы CLI, класс
обратимости и функция CLI, в которую диспетчеризуется вызов. Описан и протестирован без зависимости от textual.

Консоль не реализует логику команд заново: она запускает аргументы CLI записи как подпроцесс (см.
`process_argv`), благодаря чему функция CLI, указанная в `function`, выполняет работу со всеми
существующими проверками (блокировки ledger, `--confirm RESET`, отказ при дрейфе файлов).
Тест tests/console/test_console_catalog.py проверяет, что каждый набор аргументов действительно передаётся в эту функцию.
"""

from __future__ import annotations

import re
import shlex
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Mapping, Sequence

from ...gate_runner.gate_runner import project_python
from .data import BIN_HARNESS_PATH


class Reversibility(Enum):
    """Классы обратимости команд, определяющие необходимость и причину запроса подтверждения."""

    REVERSIBLE = "reversible"
    DELETES_LOCAL_DATA = "deletes-local-data"
    TERMINAL_COORDINATOR_ACTION = "terminal-coordinator-action"
    EXTERNAL_CHANGE = "external-change"
    OVERWRITES_MANAGED_FILES = "overwrites-managed-files"
    DOWNLOADS_FILES = "downloads-files"


# Why an irreversible class needs a confirmation - shown on the confirmation screen.
CONFIRMATION_REASONS = {
    Reversibility.DELETES_LOCAL_DATA: "Команда удаляет локальные данные — восстановить их нельзя.",
    Reversibility.TERMINAL_COORDINATOR_ACTION: (
        "Команда записывает терминальное решение coordinator — отменить его нельзя."
    ),
    Reversibility.EXTERNAL_CHANGE: (
        "Команда меняет внешнюю систему: это видят другие люди или это расходует токены."
    ),
    Reversibility.OVERWRITES_MANAGED_FILES: (
        "Команда перезаписывает файлы харнесса в проекте (управляемые или seed) — незакоммиченные правки в них пропадут."
    ),
    Reversibility.DOWNLOADS_FILES: (
        "Команда скачивает файлы из сети (PyPI, нужны доступ и время) и заменяет локальный bundle парсеров проекта."
    ),
}

# Short presentation labels; the confirmation classes and their reasons remain authoritative.
REVERSIBILITY_LABELS = {
    Reversibility.REVERSIBLE: "✔ обратимо",
    Reversibility.DELETES_LOCAL_DATA: "⊘ удаление",
    Reversibility.TERMINAL_COORDINATOR_ACTION: "⚠ решение",
    Reversibility.EXTERNAL_CHANGE: "⚠ внешнее",
    Reversibility.OVERWRITES_MANAGED_FILES: "⚠ перезапись",
    Reversibility.DOWNLOADS_FILES: "⚠ загрузка",
}

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
_REPO = "repo"


@dataclass(frozen=True)
class CatalogEntry:
    """Запись команды в каталоге: параметры CLI с плейсхолдерами `{repo}` и `{<входное поле>}`, класс обратимости, целевая функция и признак записи состояния проекта."""

    key: str
    title: str
    argv: tuple[str, ...]
    reversibility: Reversibility
    function: str
    typed_confirmation: str | None = None
    # Runs `python` under the repository's dev environment (`.harness/.venv`: pytest, mypy, ...)
    # instead of the console's own interpreter - only for this repository's verification script.
    dev_environment: bool = False
    # A read writes no project state and runs beside the console server's one mutating job. Every
    # other command takes that slot, so a new entry is serialized until it is declared a read.
    # Reversibility only chooses the confirmation: a reversible command that writes a cache, a
    # ledger record or a generated file is still a mutation.
    read_only: bool = False

    @property
    def needs_confirmation(self) -> bool:
        """Определяет, требует ли команда подтверждения перед запуском (любой класс, кроме REVERSIBLE)."""
        return self.reversibility is not Reversibility.REVERSIBLE

    def available(self, repo: Path) -> bool:
        """Проверяет доступность команды для запуска в репозитории (существование необходимого скрипта)."""
        if self.argv[0] != "python":
            return True
        # The script is the first argument after the interpreter flags (`-B`); a script of the
        # harness package is given by its absolute path, a project script relative to `repo`.
        script = Path(next(part for part in self.argv[1:] if not part.startswith("-")))
        return (script if script.is_absolute() else repo / script).is_file()

    @property
    def inputs(self) -> tuple[str, ...]:
        """Возвращает список имён параметров команды, которые требуется запросить у пользователя."""
        names: list[str] = []
        for part in self.argv:
            for name in _PLACEHOLDER.findall(part):
                if name != _REPO and name not in names:
                    names.append(name)
        return tuple(names)

    def accepts(self, values: Mapping[str, str]) -> bool:
        """Проверяет, что значения заданы ровно для входных полей команды и ни одно не пустое."""
        return set(values) == set(self.inputs) and all(
            value.strip() for value in values.values()
        )

    def cli_argv(
        self, repo: Path, values: Mapping[str, str] | None = None
    ) -> list[str]:
        """Формирует список аргументов CLI с подстановкой значений параметров вместо плейсхолдеров."""
        known = {_REPO: str(repo), **(values or {})}
        return [
            _PLACEHOLDER.sub(lambda match: known.get(match[1], f"<{match[1]}>"), part)
            for part in self.argv
        ]

    def cli_line(self, repo: Path, values: Mapping[str, str] | None = None) -> str:
        """Возвращает экранированную строковую команду CLI для отображения в интерфейсе."""
        return shlex.join(self.cli_argv(repo, values))


def seed_update_entry(paths: Sequence[str]) -> CatalogEntry:
    """`harness update` that overwrites only the chosen seed files (`--force-seed-file` per path)."""
    flags = tuple(part for path in paths for part in ("--force-seed-file", path))
    return CatalogEntry(
        "update-seed-selected",
        "Обновить харнесс с перезаписью выбранных seed-файлов",
        ("harness", "update", "{repo}", *flags),
        Reversibility.OVERWRITES_MANAGED_FILES,
        "harness/bin/harness.py:cmd_update",
    )


def _safe_seed_path(path: str) -> bool:
    """A project-relative POSIX path that cannot be read as a flag or leave the project."""
    return (
        bool(path)
        and not path.startswith(("-", "/"))
        and "\\" not in path
        and ".." not in path.split("/")
    )


@dataclass(frozen=True)
class SeedUpdateCommand:
    """`harness update` over the seed files a job names in its one repeatable field `paths`
    (one path per line), as a console server job; the argv is `seed_update_entry`'s."""

    key: str
    title: str
    reversibility: Reversibility
    read_only: bool = False
    inputs: tuple[str, ...] = ("paths",)

    @property
    def needs_confirmation(self) -> bool:
        return self.reversibility is not Reversibility.REVERSIBLE

    def available(self, repo: Path) -> bool:
        return True

    @staticmethod
    def paths(values: Mapping[str, str]) -> list[str]:
        return [line for line in values.get("paths", "").splitlines() if line.strip()]

    def accepts(self, values: Mapping[str, str]) -> bool:
        """Exactly `paths`, with at least one path and every path safe."""
        paths = self.paths(values)
        return (
            set(values) == {"paths"}
            and bool(paths)
            and all(_safe_seed_path(path) for path in paths)
        )

    def cli_argv(
        self, repo: Path, values: Mapping[str, str] | None = None
    ) -> list[str]:
        return seed_update_entry(self.paths(values or {})).cli_argv(repo)


UPDATE_SEED_SELECTED = SeedUpdateCommand(
    "update-seed-selected",
    "Обновить харнесс с перезаписью выбранных seed-файлов",
    Reversibility.OVERWRITES_MANAGED_FILES,
)


def parsers_install_entry(languages: Sequence[str]) -> CatalogEntry:
    """`harness parsers install` for the chosen languages (`--language` per language)."""
    flags = tuple(part for key in languages for part in ("--language", key))
    return CatalogEntry(
        "parsers-install",
        "Установить парсеры для выбранных языков",
        ("harness", "parsers", "install", "{repo}", *flags),
        Reversibility.DOWNLOADS_FILES,
        "harness/bin/harness.py:cmd_parsers",
    )


def process_argv(
    cli_argv: Sequence[str], repo: Path | None = None, *, dev_environment: bool = False
) -> list[str]:
    """Преобразует CLI-команду в список аргументов подпроцесса с выбором нужного интерпретатора Python."""
    head, *rest = cli_argv
    if head == "harness":
        return [sys.executable, str(BIN_HARNESS_PATH), *rest]
    if head == "python":
        if dev_environment and repo is not None:
            return [str(project_python(repo)), *rest]
        return [sys.executable, *rest]
    return list(cli_argv)


_HARNESS_CLI = "harness/bin/harness.py"
_COORDINATOR = "harness.orchestration.coordinator"
_COORDINATOR_SCRIPT = ".harness/orchestration/coordinator.py"

HARNESS_COMMANDS: tuple[CatalogEntry, ...] = (
    CatalogEntry(
        "init",
        "Установить харнесс",
        ("harness", "init", "{repo}"),
        Reversibility.OVERWRITES_MANAGED_FILES,
        f"{_HARNESS_CLI}:cmd_init",
    ),
    CatalogEntry(
        "update",
        "Обновить харнесс",
        ("harness", "update", "{repo}"),
        Reversibility.OVERWRITES_MANAGED_FILES,
        f"{_HARNESS_CLI}:cmd_update",
    ),
    CatalogEntry(
        "update-force-managed",
        "Обновить харнесс с перезаписью управляемых файлов",
        ("harness", "update", "{repo}", "--force-managed-files"),
        Reversibility.OVERWRITES_MANAGED_FILES,
        f"{_HARNESS_CLI}:cmd_update",
    ),
    CatalogEntry(
        "update-force-seed",
        "Обновить харнесс с перезаписью seed-файлов",
        ("harness", "update", "{repo}", "--force-seed-files"),
        Reversibility.OVERWRITES_MANAGED_FILES,
        f"{_HARNESS_CLI}:cmd_update",
    ),
    CatalogEntry(
        "diff",
        "Дрейф управляемых файлов",
        ("harness", "diff", "{repo}"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_diff",
        read_only=True,
    ),
    CatalogEntry(
        "adopt",
        "Внедрить харнесс в существующий проект",
        ("harness", "adopt", "{repo}"),
        Reversibility.OVERWRITES_MANAGED_FILES,
        f"{_HARNESS_CLI}:cmd_adopt",
    ),
    CatalogEntry(
        "cleanup",
        "Очистка .harness (soft): план",
        ("harness", "cleanup", "{repo}"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_cleanup",
        read_only=True,
    ),
    CatalogEntry(
        "cleanup-hard",
        "Очистка .harness (hard): план",
        ("harness", "cleanup", "{repo}", "--mode", "hard"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_cleanup",
        read_only=True,
    ),
    CatalogEntry(
        "cleanup-apply",
        "Очистка .harness (soft): применить",
        ("harness", "cleanup", "{repo}", "--apply"),
        Reversibility.DELETES_LOCAL_DATA,
        f"{_HARNESS_CLI}:cmd_cleanup",
    ),
    CatalogEntry(
        "cleanup-hard-apply",
        "Очистка .harness (hard): применить",
        (
            "harness",
            "cleanup",
            "{repo}",
            "--mode",
            "hard",
            "--apply",
            "--confirm",
            "HARD",
        ),
        Reversibility.DELETES_LOCAL_DATA,
        f"{_HARNESS_CLI}:cmd_cleanup",
        typed_confirmation="HARD",
    ),
    CatalogEntry(
        "uninstall",
        "Удаление харнесса из проекта: план",
        ("harness", "uninstall", "{repo}"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_uninstall",
        read_only=True,
    ),
    CatalogEntry(
        "uninstall-apply",
        "Удалить харнесс из проекта (с резервной копией изменённых файлов)",
        ("harness", "uninstall", "{repo}", "--apply", "--confirm", "UNINSTALL"),
        Reversibility.DELETES_LOCAL_DATA,
        f"{_HARNESS_CLI}:cmd_uninstall",
        typed_confirmation="UNINSTALL",
    ),
    CatalogEntry(
        "registry",
        "Пересобрать реестр скиллов",
        ("harness", "registry", "{repo}"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_registry",
    ),
    CatalogEntry(
        "lock-project-skills",
        "Зафиксировать скиллы проекта",
        ("harness", "lock-project-skills", "{repo}"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_lock_project_skills",
    ),
    CatalogEntry(
        "list",
        "Список скиллов",
        ("harness", "list", "{repo}"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_list",
        read_only=True,
    ),
    CatalogEntry(
        "health",
        "Health-отчёт",
        ("harness", "health", "{repo}"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_health",
        read_only=True,
    ),
    CatalogEntry(
        "health-fix",
        "Health-отчёт с локальными фиксами",
        ("harness", "health", "{repo}", "--fix"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_health",
    ),
    CatalogEntry(
        "health-online-fix",
        "Health-отчёт с онлайн-проверками и созданием лейблов",
        ("harness", "health", "{repo}", "--online", "--fix"),
        Reversibility.EXTERNAL_CHANGE,
        f"{_HARNESS_CLI}:cmd_health",
    ),
    CatalogEntry(
        "repo-map",
        "Построить Repo Map для HEAD",
        (
            "python",
            ".harness/repo_map/repo_map.py",
            "--repo",
            "{repo}",
            "--commit",
            "HEAD",
        ),
        Reversibility.REVERSIBLE,
        "harness/repo_map/repo_map.py:main",
    ),
    CatalogEntry(
        "parser-bundle",
        "Собрать parser bundle из wheelhouse",
        (
            "python",
            "scripts/build_parser_bundle.py",
            "--wheelhouse",
            "{wheelhouse}",
            "--out",
            ".harness/.sandboxes/cache/repo_map/parser_bundle/registry",
        ),
        Reversibility.REVERSIBLE,
        "scripts/build_parser_bundle.py:main",
    ),
    CatalogEntry(
        "verify",
        "Полная проверка (verify)",
        ("python", "scripts/verify.py"),
        Reversibility.REVERSIBLE,
        "scripts/verify.py:main",
        dev_environment=True,
    ),
    CatalogEntry(
        "worktree-remove",
        "Удалить worktree",
        ("harness", "worktree-remove", "{repo}", "{worktree}"),
        Reversibility.DELETES_LOCAL_DATA,
        f"{_HARNESS_CLI}:cmd_worktree_remove",
    ),
    CatalogEntry(
        "ledger-migrate",
        "Мигрировать ledger",
        ("python", _COORDINATOR_SCRIPT, "--repo", "{repo}", "ledger", "migrate"),
        Reversibility.REVERSIBLE,
        f"{_COORDINATOR}:migrate_ledger",
    ),
    CatalogEntry(
        "ledger-clean",
        "Удалить осиротевшие записи ledger",
        ("python", _COORDINATOR_SCRIPT, "--repo", "{repo}", "ledger", "clean"),
        Reversibility.DELETES_LOCAL_DATA,
        f"{_COORDINATOR}:clean_ledger",
    ),
    CatalogEntry(
        "ledger-reset",
        "Сбросить ledger на пустое поколение",
        (
            "python",
            _COORDINATOR_SCRIPT,
            "--repo",
            "{repo}",
            "ledger",
            "reset",
            "--confirm",
            "RESET",
        ),
        Reversibility.DELETES_LOCAL_DATA,
        f"{_COORDINATOR}:reset_ledger",
        typed_confirmation="RESET",
    ),
)

# Harness commands the Harness menu does not list: the "Update Harness" screen runs them.
HARNESS_MENU_HIDDEN = frozenset(
    {"init", "update", "update-force-managed", "update-force-seed", "adopt"}
)


@dataclass(frozen=True)
class DiagnosticsCheckFixCommand:
    """Targeted `harness health --fix --check <id> --json` for one auto-fixable check."""

    key: str
    title: str
    reversibility: Reversibility
    online: bool = False
    read_only: bool = False
    inputs: tuple[str, ...] = ("check_id",)

    @property
    def needs_confirmation(self) -> bool:
        return self.reversibility is not Reversibility.REVERSIBLE

    def available(self, repo: Path) -> bool:
        return True

    def accepts(self, values: Mapping[str, str]) -> bool:
        """Accept exactly one whitelisted auto-fixable `check_id` (no flags, no manual checks)."""
        from ...health.registry import FIXERS, ONLINE_FIXERS

        if set(values) != {"check_id"}:
            return False
        check_id = values["check_id"]
        if not check_id or check_id != check_id.strip() or check_id.startswith("-"):
            return False
        if check_id not in FIXERS:
            return False
        return self.online or check_id not in ONLINE_FIXERS

    def cli_argv(
        self, repo: Path, values: Mapping[str, str] | None = None
    ) -> list[str]:
        check_id = (values or {}).get("check_id", "<check_id>")
        flags = ("--online", "--fix") if self.online else ("--fix",)
        return ["harness", "health", str(repo), *flags, "--check", check_id, "--json"]

    def cli_line(self, repo: Path, values: Mapping[str, str] | None = None) -> str:
        return shlex.join(self.cli_argv(repo, values))


# The Diagnostics screen's fixes: `harness health --fix` that prints the `--json` report, so the
# screen reads back which fixes were applied. They are not listed in the Harness menu.
DIAGNOSTICS_COMMANDS: tuple[CatalogEntry | DiagnosticsCheckFixCommand, ...] = (
    CatalogEntry(
        "diagnostics-fix",
        "Применить локальные фиксы Диагностики",
        ("harness", "health", "{repo}", "--fix", "--json"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_health",
    ),
    CatalogEntry(
        "diagnostics-online-fix",
        "Применить фиксы Диагностики с онлайн-проверками",
        ("harness", "health", "{repo}", "--online", "--fix", "--json"),
        Reversibility.EXTERNAL_CHANGE,
        f"{_HARNESS_CLI}:cmd_health",
    ),
    DiagnosticsCheckFixCommand(
        "diagnostics-fix-check",
        "Применить локальный фикс одной проверки Диагностики",
        Reversibility.REVERSIBLE,
        online=False,
    ),
    DiagnosticsCheckFixCommand(
        "diagnostics-online-fix-check",
        "Применить онлайн-фикс одной проверки Диагностики",
        Reversibility.EXTERNAL_CHANGE,
        online=True,
    ),
)

# The task board's status change of one ticket: `harness ticket-status` enforces the transitions and
# replaces the ticket's `status::*` label in the tracker, so it is an external change behind a
# confirmation and the one mutating slot. Only the board starts it; no menu lists it.
BOARD_STATUS = CatalogEntry(
    "board-status",
    "Сменить статус тикета",
    (
        "harness",
        "ticket-status",
        "{repo}",
        "--spec",
        "{spec}",
        "--ticket",
        "{ticket}",
        "--to",
        "{to}",
    ),
    Reversibility.EXTERNAL_CHANGE,
    f"{_HARNESS_CLI}:cmd_ticket_status",
)
BOARD_COMMANDS: tuple[CatalogEntry, ...] = (BOARD_STATUS,)

# The human decision on one Review benchmark finding (ADR 0055): it replaces `adjudications.json` of
# the run and scores its report again, so another decision undoes it and no confirmation is asked.
# Only the «Review benchmark» section starts it; no menu lists it. Each value is one argument with
# its flag, so a rationale that starts with `-` stays a text.
REVIEW_BENCHMARK_ADJUDICATE = CatalogEntry(
    "review-benchmark-adjudicate",
    "Записать решение по находке Review benchmark",
    (
        "python",
        "-B",
        str(
            BIN_HARNESS_PATH.parents[1]
            / "console" / "backend" / "infrastructure" / "review_benchmark_command.py"
        ),
        "--repo",
        "{repo}",
        *(
            f"--{name}={{{name}}}"
            for name in ("run", "finding", "verdict", "by", "rationale", "expected")
        ),
    ),
    Reversibility.REVERSIBLE,
    "harness/console/backend/infrastructure/review_benchmark_command.py:main",
)
REVIEW_BENCHMARK_COMMANDS: tuple[CatalogEntry, ...] = (REVIEW_BENCHMARK_ADJUDICATE,)

# The Repo Map screen's build of the map for the HEAD it showed, run as a console server job whose
# stdout is the map; it is not listed in the Harness menu.
# The CLI of the harness package the server runs, so the build never depends on a copy installed
# in the project; `-B` keeps `__pycache__` out of the project, as the context builder does.
REPO_MAP_BUILD = CatalogEntry(
    "repo-map-build",
    "Построить Repo Map для показанного HEAD",
    (
        "python",
        "-B",
        str(BIN_HARNESS_PATH.parents[1] / "repo_map" / "repo_map.py"),
        "--repo",
        "{repo}",
        "--commit",
        "{commit}",
        "--no-cache",
    ),
    Reversibility.REVERSIBLE,
    "harness/repo_map/repo_map.py:main",
)
REPO_MAP_COMMANDS: tuple[CatalogEntry, ...] = (REPO_MAP_BUILD,)

# The Repo Map section's own commands; they are not listed in the Harness menu.
MEMORY_COMMANDS: tuple[CatalogEntry, ...] = (
    CatalogEntry(
        "memory-build",
        "Инициализировать память проекта",
        ("harness", "memory", "build", "{repo}"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_memory",
    ),
    CatalogEntry(
        "memory-sync",
        "Синхронизировать память проекта",
        ("harness", "memory", "sync", "{repo}"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_memory",
    ),
    CatalogEntry(
        "memory-rebuild",
        "Пересобрать память проекта с нуля",
        ("harness", "memory", "rebuild", "{repo}"),
        Reversibility.REVERSIBLE,
        f"{_HARNESS_CLI}:cmd_memory",
    ),
)

# «Открыть проект»: the installation of the chosen capability into the project the console server
# serves, run as its job; the plan action (init / adopt / update) is the key. They are not listed
# in the Harness menu.
SETUP_COMMANDS: tuple[CatalogEntry, ...] = tuple(
    CatalogEntry(
        f"setup-{action}",
        "Установить харнесс в выбранный проект",
        ("harness", action, "{repo}", "--capability", "{capability}"),
        Reversibility.OVERWRITES_MANAGED_FILES,
        f"{_HARNESS_CLI}:cmd_{action}",
    )
    for action in ("init", "adopt", "update")
)

# «Настройка»: the configuration writes, run as console server jobs by the configuration CLI of
# the harness package the server runs; a draft travels as one `request` (see
# `configuration_writes`). Writing the configuration files themselves overwrites seed files of
# the project; saving a version or recovering an interrupted write does not. They are not listed
# in the Harness menu.
_CONFIGURATION_CLI = str(Path(__file__).resolve().parent / "configuration_cli.py")
_CONFIGURATION_FUNCTION = "harness/console/kernel/configuration_cli.py:main"


def _configuration(
    key: str,
    title: str,
    operation: str,
    reversibility: Reversibility,
    request: bool = True,
) -> CatalogEntry:
    return CatalogEntry(
        f"configuration-{key}",
        title,
        (
            "python",
            "-B",
            _CONFIGURATION_CLI,
            operation,
            "--repo",
            "{repo}",
            *(("--request", "{request}") if request else ()),
        ),
        reversibility,
        _CONFIGURATION_FUNCTION,
    )


CONFIGURATION_COMMANDS: tuple[CatalogEntry, ...] = (
    _configuration(
        "save-draft",
        "Сохранить черновик настройки как версию",
        "save-draft",
        Reversibility.REVERSIBLE,
    ),
    _configuration(
        "save-current",
        "Сохранить текущую конфигурацию как версию",
        "save-current",
        Reversibility.REVERSIBLE,
    ),
    _configuration(
        "apply",
        "Применить конфигурацию",
        "apply",
        Reversibility.OVERWRITES_MANAGED_FILES,
    ),
    _configuration(
        "adapters",
        "Обновить адаптеры runtime",
        "adapters",
        Reversibility.OVERWRITES_MANAGED_FILES,
    ),
    _configuration(
        "recover",
        "Восстановить незавершённую запись конфигурации",
        "recover",
        Reversibility.REVERSIBLE,
        request=False,
    ),
    _configuration(
        "restore",
        "Восстановить версию конфигурации",
        "restore",
        Reversibility.OVERWRITES_MANAGED_FILES,
    ),
    _configuration(
        "skill-profiles",
        "Применить профили скиллов",
        "skill-profiles",
        Reversibility.OVERWRITES_MANAGED_FILES,
    ),
    _configuration(
        "standards",
        "Применить настройки стандартов",
        "standards",
        Reversibility.OVERWRITES_MANAGED_FILES,
    ),
)
