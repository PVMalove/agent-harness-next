"""`harness uninstall` removes everything init installed and keeps what the project changed."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from harness.health import git_hooks
from harness.uninstall import BACKUP_DIR, CONFIRM_WORD, apply_uninstall, plan_uninstall

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "harness" / "bin" / "harness.py"


def git(repo: Path, *args: str) -> str:
    """Выполнить команду git в указанном репозитории и вернуть stdout."""
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return result.stdout.strip()


def harness(*args: str) -> subprocess.CompletedProcess[str]:
    """Exercise the packager application boundary in-process, without a Python CLI child.

    Executable wiring remains covered by the installed-memory smoke. These checks
    concern the install/update/uninstall effects and their diagnostics.
    """
    from harness.bin import harness as cli

    stdout, stderr = io.StringIO(), io.StringIO()
    with (
        mock.patch.object(sys, "argv", [str(CLI), *args]),
        mock.patch.object(sys, "stdin", io.StringIO()),
        contextlib.redirect_stdout(stdout),
        contextlib.redirect_stderr(stderr),
    ):
        try:
            code = cli.main()
        except SystemExit as exc:
            code = int(exc.code or 0)
    return subprocess.CompletedProcess(
        [str(CLI), *args], code, stdout.getvalue(), stderr.getvalue()
    )


def copy_installed_repo(template: Path, destination: Path) -> Path:
    """Copy a cached `harness init` repository, preserving directory symlinks on Windows.

    `shutil.copytree(..., symlinks=True)` visits `.agents` and `.claude` before `.harness`
    and calls `os.symlink(target, dst)` without `target_is_directory=True`. On Windows, when
    the relative target does not exist yet in `destination`, Windows creates a file symlink
    instead of a directory symlink, causing later `Path.is_dir()` checks to raise `WinError 5`.
    """
    deferred_links: list[tuple[Path, str, bool]] = []

    def _ignore_symlinks(directory: str, names: list[str]) -> list[str]:
        ignored: list[str] = []
        src_dir = Path(directory)
        for name in names:
            src_path = src_dir / name
            if src_path.is_symlink():
                rel = src_path.relative_to(template)
                deferred_links.append((rel, os.readlink(src_path), src_path.is_dir()))
                ignored.append(name)
        return ignored

    shutil.copytree(template, destination, ignore=_ignore_symlinks)
    for rel, target, is_dir in deferred_links:
        link_path = destination / rel
        link_path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, link_path, target_is_directory=is_dir)
    # The settings hold the absolute path of the hooks, which `harness update` refreshes after a move.
    settings = destination / ".claude/settings.local.json"
    if settings.is_file():
        moved = settings.read_bytes().replace(
            template.resolve().as_posix().encode(),
            destination.resolve().as_posix().encode(),
        )
        settings.write_bytes(moved)
    return destination


class UninstallTests(unittest.TestCase):
    """Полное удаление харнесса из проекта, установленного через `init`."""

    def setUp(self) -> None:
        """Создать git-репозиторий и установить в него харнесс."""
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.repo = Path(self.temporary.name) / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-b", "main")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "test@example.invalid")
        (self.repo / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-m", "test: initial fixture")
        installed = harness(
            "init",
            str(self.repo),
            "--capability",
            "engineering-suite",
            "--capability",
            "backend-orchestration",
        )
        self.assertEqual(installed.returncode, 0, installed.stderr)

    def _project_files(self) -> set[str]:
        """Все файлы рабочей копии, кроме `.git` и резервной копии удаления."""
        return {
            path.relative_to(self.repo).as_posix()
            for path in self.repo.rglob("*")
            if (path.is_file() or path.is_symlink())
            and ".git" not in path.relative_to(self.repo).parts[:1]
            and BACKUP_DIR not in path.relative_to(self.repo).parts[:1]
        }

    def test_uninstall_restores_the_project_and_backs_up_its_own_changes(
        self,
    ) -> None:
        """Проверить, что удаление возвращает проект к исходному виду и сохраняет его изменения."""
        rule = next((self.repo / ".claude" / "rules").glob("*.md"))
        rule.write_text("project edit\n", encoding="utf-8")
        second_runtime_hooks = self.repo / ".codex" / "hooks.json"
        second_runtime_hooks.write_text('{"hooks": {}}\n', encoding="utf-8")
        own_skill = self.repo / ".harness" / "skills" / "my-skill" / "SKILL.md"
        own_skill.parent.mkdir(parents=True)
        own_skill.write_text("# mine\n", encoding="utf-8")

        self.assertEqual(
            {path.name for path in git_hooks.installed(self.repo)},
            set(git_hooks.GIT_HOOKS),
        )

        plan = plan_uninstall(self.repo)
        self.assertIsNone(plan["blocked"])
        self.assertIn(rule.relative_to(self.repo).as_posix(), plan["backup"])
        self.assertIn(".harness/skills/my-skill/SKILL.md", plan["backup"])
        self.assertIn(".codex/hooks.json", plan["backup"])
        self.assertIn(".harness/project.json", plan["backup"])
        self.assertNotIn("CLAUDE.md", plan["backup"])
        self.assertTrue((self.repo / ".harness").exists())

        result = apply_uninstall(self.repo, plan, confirm=CONFIRM_WORD)

        self.assertEqual(result["failed"], [])
        self.assertEqual(self._project_files(), {".gitignore"})
        self.assertEqual(git_hooks.installed(self.repo), [])
        self.assertEqual(
            (self.repo / ".gitignore").read_text(encoding="utf-8"), "node_modules/\n"
        )
        backup = Path(result["backup_dir"] or "")
        self.assertEqual(
            (backup / rule.relative_to(self.repo)).read_text(encoding="utf-8"),
            "project edit\n",
        )
        self.assertEqual(
            (backup / ".codex/hooks.json").read_text(encoding="utf-8"),
            '{"hooks": {}}\n',
        )
        self.assertEqual(
            (backup / ".harness/skills/my-skill/SKILL.md").read_text(encoding="utf-8"),
            "# mine\n",
        )
        self.assertEqual(plan_uninstall(self.repo)["remove"], [])

    def test_uninstall_is_blocked_while_a_batch_is_active(self) -> None:
        """Проверить, что активный batch оркестрации блокирует удаление."""
        batches = self.repo / ".harness" / "orchestration" / "state" / "batches"
        batches.mkdir(parents=True)
        (batches / "batch-1.json").write_text(
            json.dumps({"state": "active", "worktree": ".harness/.sandboxes/wt"}),
            encoding="utf-8",
        )
        plan = plan_uninstall(self.repo)
        self.assertIn("активные batch", plan["blocked"] or "")
        with self.assertRaisesRegex(ValueError, "активные batch"):
            apply_uninstall(self.repo, plan, confirm=CONFIRM_WORD)
        self.assertTrue((self.repo / ".harness").is_dir())

    def test_uninstall_backs_up_standards_local_and_config_and_skips_index(
        self,
    ) -> None:
        """Проверить, что uninstall сохраняет standards.json и local/, пропуская INDEX.md."""
        standards_dir = self.repo / ".harness" / "standards"
        local_doc = standards_dir / "local" / "L01-custom.md"
        local_doc.parent.mkdir(parents=True, exist_ok=True)
        local_doc.write_text("# local\n", encoding="utf-8")
        (standards_dir / "INDEX.md").write_text("# generated\n", encoding="utf-8")
        (self.repo / ".harness" / "standards.json").write_text(
            '{"languages": ["python"]}\n', encoding="utf-8"
        )

        plan = plan_uninstall(self.repo)
        self.assertIn(".harness/standards.json", plan["backup"])
        self.assertIn(".harness/standards/local/L01-custom.md", plan["backup"])
        self.assertNotIn(".harness/standards/INDEX.md", plan["backup"])

    def test_copy_installed_repo_defers_directory_symlinks_until_targets_exist(
        self,
    ) -> None:
        """Проверить, что копирование шаблона создаёт directory symlink после копирования целей."""
        copied = Path(self.temporary.name) / "copied"
        calls: list[tuple[Path, str, bool, bool]] = []
        real_symlink = os.symlink

        def record_symlink(
            src: str, dst: Path, *, target_is_directory: bool = False
        ) -> None:
            calls.append(
                (
                    Path(dst).relative_to(copied),
                    src,
                    target_is_directory,
                    (copied / ".harness" / "skills").is_dir(),
                )
            )
            real_symlink(src, dst, target_is_directory=target_is_directory)

        with mock.patch(
            "tests.core.test_uninstall.os.symlink", side_effect=record_symlink
        ):
            copy_installed_repo(self.repo, copied)

        if (self.repo / ".agents" / "skills").is_symlink():
            self.assertTrue((copied / ".agents" / "skills").is_dir())
            self.assertTrue((copied / ".claude" / "skills").is_dir())
            self.assertGreaterEqual(len(calls), 2)
            for rel, _target, is_dir, target_existed in calls:
                self.assertTrue(is_dir, rel)
                self.assertTrue(target_existed, rel)


if __name__ == "__main__":
    unittest.main()
