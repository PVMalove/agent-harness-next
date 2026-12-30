"""Seed-file installation, baseline tracking, and atomic lock persistence for Harness CLI.

Extracted from ``harness/bin/harness.py`` so seed-management logic can be imported and tested
without invoking CLI bootstrap side effects.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, NamedTuple

from harness.health.hook_catalog import HOOKS_DIR, RETIRED_HOOKS, runtimes
from harness.health.model import JsonObject
from harness.health.project_files import (
    LOCK_REL,
    digest,
    fail,
    seed_baseline_problems,
)
from harness.package_snapshot import (
    INSTRUCTIONS_TARGET,
    load_lock,
    seed_template_files,
    seed_template_sources,
)


def write_lock(repo: Path, lock: JsonObject) -> None:
    """Записать .harness/harness.lock: единственный писатель lock — CLI harness."""
    lock_path = repo / LOCK_REL
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = stat.S_IMODE(lock_path.stat().st_mode)
    except FileNotFoundError:
        # NamedTemporaryFile creates 0600; a new lock gets the umask default of open().
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    data = (json.dumps(lock, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=lock_path.parent, prefix=f".{lock_path.name}.", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(mode)
        os.replace(temporary, lock_path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_seed_baseline(lock: JsonObject | None) -> dict[str, str | None] | None:
    """Baseline seed-файлов из lock (`seed_files`); None — ключа нет. Неверный формат — ошибка."""
    if lock is None or "seed_files" not in lock:
        return None
    value = lock["seed_files"]
    problems = seed_baseline_problems(value)
    if problems:
        fail(
            f"invalid seed_files in {LOCK_REL.as_posix()}: {'; '.join(problems)} "
            "(restore the lock from git or fix seed_files, then retry)"
        )
    return dict(value)


def hook_template_files() -> dict[str, bytes]:
    """Эталоны файлов `.claude/hooks/` для проверки дрейфа."""
    return {
        relative: source.read_bytes()
        for relative, source in seed_template_sources(
            orchestration_enabled=False
        ).items()
        if relative.startswith(f"{HOOKS_DIR}/")
    }


def baselined_seed_files(
    repo: Path, *, orchestration_enabled: bool
) -> dict[str, bytes]:
    """Seed-файлы с baseline в lock: все seed-шаблоны, кроме файлов hooks runtime."""
    configs = {adapter.config for adapter in runtimes()}
    return {
        relative: content
        for relative, content in seed_template_files(
            repo, orchestration_enabled=orchestration_enabled
        ).items()
        if relative not in configs
    }


class MovedSection(NamedTuple):
    """Раздел seed-руководства, источник которого переехал: правило или процедура."""

    section: str
    target: str
    kind: Literal["rule", "procedure"]


# Seed guides whose rules (ADR 0039) or procedures (ADR 0037) moved to another owner: the old section
# is a pointer now, so a project-edited copy keeps text that no runtime reads as its source.
SEED_MOVED_SECTIONS: dict[str, tuple[MovedSection, ...]] = {
    f"{INSTRUCTIONS_TARGET}/git-workflow.md": (
        MovedSection(
            "раздел 1 (Fundamental Constraints & Tooling)",
            ".claude/rules/git-delivery.md",
            "rule",
        ),
    ),
    f"{INSTRUCTIONS_TARGET}/worktrees.md": (
        MovedSection(
            "правила Conventions", ".claude/rules/worktree-conventions.md", "rule"
        ),
        MovedSection(
            "раздел Coordinator issue worktree",
            ".harness/skills/implement/references/issue-worktree.md",
            "procedure",
        ),
    ),
    f"{INSTRUCTIONS_TARGET}/test-author.md": (
        MovedSection(
            "раздел 6 (короткий маршрут /fast-implement)",
            ".harness/skills/fast-implement/SKILL.md",
            "procedure",
        ),
        MovedSection(
            "раздел 7 (полный маршрут /implement)",
            ".harness/orchestration/roles/references/developer-test-author.md",
            "procedure",
        ),
    ),
}


def moved_section_notices(relative: str) -> list[str]:
    """Строки о переезде источников правил и процедур seed-файла; пустой список, если их нет."""
    notices = []
    for moved in SEED_MOVED_SECTIONS.get(relative, ()):
        if moved.kind == "rule":
            notices.append(
                f"Источник правил переехал: {moved.section} → {moved.target} — локальный текст "
                "старого раздела больше не грузится как правило; сверьте правку с новым файлом"
            )
        else:
            notices.append(
                f"Источник процедуры переехал: {moved.section} → {moved.target} — локальный "
                "текст старого раздела больше не читается как источник; сверьте правку с новым "
                "файлом"
            )
    return notices


FORCED_REASON = "перезаписан по флагу"
OUTDATED_REASON = "устарел по версии"
MIGRATED_REASON = "переведён на единый вход guard.sh, прежняя версия с ним не работает"
SEED_BACKUP_REL = Path(".harness/.sandboxes/seed-backups")


class SeedBackup:
    """Каталог бэкапа seed-файлов одного запуска: создаётся при первой перезаписи, не раньше."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.directory: Path | None = None

    def save(self, relative: str) -> None:
        """Скопировать прежние байты seed-файла в бэкап; ошибка завершает команду до записи."""
        try:
            if self.directory is None:
                root = self.repo / SEED_BACKUP_REL
                stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
                candidate, number = root / stamp, 1
                while candidate.exists():
                    candidate, number = root / f"{stamp}-{number}", number + 1
                candidate.mkdir(parents=True)
                self.directory = candidate
            target = self.directory / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.repo / relative, target)
        except OSError as exc:
            fail(
                f"cannot back up seed file {relative} to {SEED_BACKUP_REL.as_posix()}: "
                f"{exc}; the file was left unchanged"
            )

    def label(self) -> str:
        """Путь каталога бэкапа от корня проекта для вывода."""
        assert self.directory is not None
        return self.directory.relative_to(self.repo).as_posix()


class SeedInstall:
    """Один шаг seed в init/adopt/update: решение по каждому seed-файлу и его baseline в lock.

    Существующий файл, равный шаблону, — текущий: получает baseline хэша шаблона без записи.
    Равный своему baseline-хэшу, но не шаблону, — устарел по версии: заменяется с бэкапом.
    С baseline (хэш или null), не равный ни ему, ни шаблону, — изменён локально; без записи в
    lock и не равный шаблону — без baseline. Оба остаются как есть, пока их не выбрал force-флаг.
    Нет файла — он создаётся. Каждая запись файла ставит baseline хэша шаблона.

    Исключение — проект с прежними hooks (`RETIRED_HOOKS`): модули нового ядра зависят друг от
    друга, поэтому `.claude/hooks/` один раз заменяется целиком. Прежние байты остаются в бэкапе."""

    def __init__(
        self, repo: Path, args: argparse.Namespace, *, orchestration_enabled: bool
    ) -> None:
        self.repo = repo
        self.templates = seed_template_files(
            repo, orchestration_enabled=orchestration_enabled
        )
        self.baselined = set(
            baselined_seed_files(repo, orchestration_enabled=orchestration_enabled)
        )
        self.baseline: dict[str, str | None] = dict(
            read_seed_baseline(load_lock(repo)) or {}
        )
        self.force_all = bool(
            getattr(args, "force_seed_files", False) or getattr(args, "force", False)
        )
        self.selected = set(getattr(args, "force_seed_file", None) or [])
        unknown = self.selected - set(self.templates)
        if unknown:
            fail(
                "--force-seed-file: not a seed file of this project: "
                + ", ".join(sorted(unknown))
            )
        self.retired = [
            f"{HOOKS_DIR}/{name}"
            for name in sorted(RETIRED_HOOKS)
            if (repo / HOOKS_DIR / name).is_file()
        ]
        self.modified: list[str] = []
        self.unbaselined: list[str] = []
        self.backup = SeedBackup(repo)
        # (path, reason) of every existing seed file this run overwrote after a backup.
        self.replaced: list[tuple[str, str]] = []

    def overwrite(self, relative: str, reason: str) -> None:
        """Сделать бэкап существующего seed-файла перед его перезаписью."""
        self.backup.save(relative)
        self.replaced.append((relative, reason))

    def report_replaced(self) -> None:
        """Напечатать блок заменённых seed-файлов с каталогом бэкапа; пустой блок не печатается."""
        if not self.replaced:
            return
        print(
            "\n[INFO] Заменены seed-файлы, прежние байты сохранены в бэкапе: "
            f"{self.backup.label()}"
        )
        for relative, reason in self.replaced:
            print(f"  - {relative} ({reason})")

    def report_kept(self) -> None:
        """Напечатать блоки изменённых локально и файлов без baseline; пустой не печатается."""
        if self.modified:
            print("\n[WARNING] Seed-файлы изменены локально и оставлены без изменений:")
            for relative in self.modified:
                print(f"  - {relative}")
                print(f"    После просмотра: --force-seed-file {relative}")
                self._report_moved(relative)
        if self.unbaselined:
            print(
                "\n[WARNING] Seed-файлы без baseline в .harness/harness.lock "
                "отличаются от шаблона и оставлены без изменений:"
            )
            for relative in self.unbaselined:
                print(f"  - {relative}")
                self._report_moved(relative)
            print(
                f"  Записать baseline: harness update {self.repo} --record-seed-baseline"
            )

    @staticmethod
    def _report_moved(relative: str) -> None:
        for notice in moved_section_notices(relative):
            print(f"    {notice}")

    def forced(self, relative: str) -> bool:
        """Перезаписывать ли файл: все seed-файлы разом или только выбранные по пути."""
        return self.force_all or relative in self.selected

    def install(self, relative: str, *, executable: bool = False) -> str | None:
        """Принять решение по seed-файлу с baseline; путь записанного файла или None."""
        data = self.templates[relative]
        target = self.repo / relative
        if target.exists():
            if target.read_bytes() == data:
                self.baseline[relative] = digest(data)
                if executable:  # Git and the runtime skip a hook without the bit
                    target.chmod(target.stat().st_mode | 0o111)
                return None
            current = self.baseline.get(relative) == digest(target.read_bytes())
            if self.forced(relative):
                self.overwrite(relative, FORCED_REASON)
            elif current:
                self.overwrite(relative, OUTDATED_REASON)
            elif self.retired and relative.startswith(f"{HOOKS_DIR}/"):
                self.overwrite(relative, MIGRATED_REASON)
            elif relative not in self.baseline:
                self.unbaselined.append(relative)
                return None
            else:
                self.modified.append(relative)
                return None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if executable:
            target.chmod(target.stat().st_mode | 0o111)
        self.baseline[relative] = digest(data)
        return str(target)

    def retire_hooks(self) -> None:
        """Убрать прежние скрипты hooks: настройки ИИ на них больше не ссылаются."""
        for name in RETIRED_HOOKS:
            self.baseline.pop(f"{HOOKS_DIR}/{name}", None)
        for relative in self.retired:
            self.backup.save(relative)
            (self.repo / relative).unlink()
        if self.retired:
            print(
                f"\n[INFO] Прежние скрипты hooks удалены ({len(self.retired)}): их правила "
                f"выполняет {HOOKS_DIR}/guard.sh. Копии — в {self.backup.label()}"
            )
            print(
                "[WARNING] Перезапустите открытые сессии ИИ в этом проекте: до перезапуска они "
                "вызывают прежние hooks, которых больше нет, и работают без защиты"
            )

    def record(self) -> None:
        """Записать baseline seed-файлов в `seed_files` lock; снимок `files` не меняется."""
        lock = load_lock(self.repo) or {}
        lock["seed_files"] = {
            relative: self.baseline[relative] for relative in sorted(self.baseline)
        }
        write_lock(self.repo, lock)


SEED_GROUP_LABELS = {
    "outdated": "устарел по версии",
    "modified": "изменён локально",
    "unbaselined": "без baseline",
}


def seed_groups(repo: Path) -> dict[str, list[str]]:
    """Отличающиеся от шаблона seed-файлы по группам: outdated, modified, unbaselined.

    Те же правила, что у `harness update`; файлы hooks runtime без baseline — modified."""
    templates = seed_template_files(
        repo, orchestration_enabled=(repo / ".harness/orchestration.json").exists()
    )
    baseline = read_seed_baseline(load_lock(repo)) or {}
    configs = {adapter.config for adapter in runtimes()}
    groups: dict[str, list[str]] = {name: [] for name in SEED_GROUP_LABELS}
    for relative, content in sorted(templates.items()):
        path = repo / relative
        if not path.is_file():
            continue
        data = path.read_bytes()
        if data == content:
            continue
        if relative in configs:
            groups["modified"].append(relative)
        elif relative not in baseline:
            groups["unbaselined"].append(relative)
        elif baseline[relative] == digest(data):
            groups["outdated"].append(relative)
        else:
            groups["modified"].append(relative)
    return groups
