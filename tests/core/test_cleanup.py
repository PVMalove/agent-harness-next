"""Cleanup only disposes of recoverable local runtime data."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import cleanup
from harness.cleanup import apply_cleanup, plan_cleanup, remove_worktree, worktree_facts
from harness.console.kernel.maintenance import REASONS_RU
from harness.orchestration.ledger.lifecycle import STORE_LEDGER_VERSION
from harness.orchestration.runtime_client import RuntimeClientError
from tests.orchestration import runtime_store_support as support
from tests.orchestration.scripted_engine import ScriptedEngine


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


class CleanupTests(unittest.TestCase):
    """Набор тестов для операций очистки хранилища (.harness)."""

    def setUp(self) -> None:
        """Подготовить тестовый git-репозиторий и временную директорию."""
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-b", "main")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "test@example.invalid")
        (self.repo / ".gitignore").write_text("/.harness/\n", encoding="utf-8")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-m", "test: initial fixture")

    def test_soft_keeps_pending_worker_report_but_can_remove_recorded_staging(
        self,
    ) -> None:
        root = self.repo / ".harness"
        inbox = root / ".sandboxes" / "scratch" / "inbox"
        inbox.mkdir(parents=True)
        pending = inbox / "dispatch-pending.json"
        recorded = inbox / "dispatch-recorded.json"
        runs = root / ".sandboxes" / "runs"
        runs.mkdir()
        active_context = runs / "review-context-dispatch-pending.json"
        finished_context = runs / "review-context-dispatch-recorded.json"
        for path in (pending, recorded, active_context, finished_context):
            path.write_text("{}", encoding="utf-8")
        batches = root / "orchestration" / "state" / "batches"
        batches.mkdir(parents=True)
        (batches / "batch-active.json").write_text(
            json.dumps(
                {
                    "state": "paused",
                    "worktree": str(self.repo),
                    "dispatches": [
                        {"dispatch_id": "dispatch-pending", "state": "dispatched"},
                        {
                            "dispatch_id": "dispatch-recorded",
                            "state": "reported",
                            "report": "reports/example.json",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )

        plan = plan_cleanup(self.repo, "soft", min_age_hours=0)

        self.assertIn(str(recorded), {item["path"] for item in plan["remove"]})
        self.assertIn(str(finished_context), {item["path"] for item in plan["remove"]})
        self.assertNotIn(str(pending), {item["path"] for item in plan["remove"]})
        self.assertNotIn(str(active_context), {item["path"] for item in plan["remove"]})
        self.assertIn(
            {
                "path": str(pending),
                "reason": "staged report is pending for dispatch dispatch-pending",
            },
            plan["skipped"],
        )

    def test_soft_previews_old_runs_scratch_logs_and_legacy_dirs_but_keeps_active_run_and_ledger(
        self,
    ) -> None:
        """Проверить, что мягкая очистка включает старые запуски, scratch и логи, но сохраняет активный запуск и ledger."""
        root = self.repo / ".harness"
        sandboxes = root / ".sandboxes"

        old_run = sandboxes / "runs" / "old"
        active_run = sandboxes / "runs" / "active"
        scratch_file = sandboxes / "scratch" / "transit.md"
        publication_file = sandboxes / "pr_body" / "pr-body-1-test.md"
        log_file = sandboxes / "logs" / "session.log"
        sandboxes_cache = sandboxes / "cache" / "rebuildable.json"
        sandboxes_reports = sandboxes / "reports" / "report.html"

        legacy_cache = root / ".cache"
        legacy_tmp = root / "tmp"
        legacy_logs = root / "test-logs"
        legacy_reports = root / "reports"
        legacy_scratch = root / "scratch"
        ledger = root / "orchestration" / "state" / "ledger.json"

        for directory in (
            old_run,
            active_run,
            scratch_file.parent,
            publication_file.parent,
            log_file.parent,
            sandboxes_cache.parent,
            sandboxes_reports.parent,
            legacy_cache,
            legacy_tmp,
            legacy_logs,
            legacy_reports,
            legacy_scratch,
            ledger.parent,
        ):
            directory.mkdir(parents=True, exist_ok=True)

        (old_run / "artifact.txt").write_text("done", encoding="utf-8")
        (active_run / ".active.json").write_text(
            json.dumps({"pid": os.getpid()}), encoding="utf-8"
        )
        scratch_file.write_text("role inbox message", encoding="utf-8")
        publication_file.write_text("transient PR body", encoding="utf-8")
        log_file.write_text("test logs", encoding="utf-8")
        sandboxes_cache.write_text("rebuildable", encoding="utf-8")
        sandboxes_reports.write_text("report", encoding="utf-8")

        (legacy_cache / "old_cache.bin").write_text("old", encoding="utf-8")
        (legacy_tmp / "old_tmp.bin").write_text("old", encoding="utf-8")
        (legacy_logs / "old.log").write_text("old", encoding="utf-8")
        (legacy_reports / "old.html").write_text("old", encoding="utf-8")
        (legacy_scratch / "old_scratch.txt").write_text("old", encoding="utf-8")
        ledger.write_text("durable", encoding="utf-8")

        plan = plan_cleanup(self.repo, "soft", min_age_hours=0)
        self.assertTrue(old_run.exists())

        expected_remove = {
            str(old_run),
            str(scratch_file),
            str(publication_file),
            str(log_file),
            str(legacy_cache),
            str(legacy_tmp),
            str(legacy_logs),
            str(legacy_reports),
            str(legacy_scratch),
        }
        self.assertEqual({item["path"] for item in plan["remove"]}, expected_remove)

        result = apply_cleanup(self.repo, plan)
        self.assertFalse(result["failed"])
        self.assertFalse(old_run.exists())
        self.assertFalse(scratch_file.exists())
        self.assertFalse(publication_file.exists())
        self.assertFalse(log_file.exists())
        self.assertFalse(legacy_cache.exists())
        self.assertFalse(legacy_scratch.exists())
        self.assertFalse(legacy_tmp.exists())
        self.assertFalse(legacy_logs.exists())
        self.assertFalse(legacy_reports.exists())

        self.assertTrue(active_run.exists())
        self.assertTrue(ledger.exists())
        self.assertTrue(sandboxes_cache.exists())
        self.assertTrue(sandboxes_reports.exists())

    def test_soft_removes_a_run_whose_windows_pid_no_longer_exists(self) -> None:
        """Проверить, что мягкая очистка удаляет запуск, чей PID больше не существует."""
        stale = self.repo / ".harness" / ".sandboxes" / "runs" / "stale"
        stale.mkdir(parents=True)
        (stale / ".active.json").write_text(
            json.dumps({"pid": 987654321}), encoding="utf-8"
        )
        plan = plan_cleanup(self.repo, "soft", min_age_hours=0)
        self.assertIn(str(stale), {item["path"] for item in plan["remove"]})
        result = apply_cleanup(self.repo, plan)
        self.assertFalse(result["failed"])
        self.assertFalse(stale.exists())

    def test_soft_does_not_terminate_a_live_run_while_checking_its_pid(self) -> None:
        """Проверить, что мягкая очистка не завершает активный процесс при проверке его PID."""
        active = self.repo / ".harness" / ".sandboxes" / "runs" / "active-child"
        active.mkdir(parents=True)
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            (active / ".active.json").write_text(
                json.dumps({"pid": process.pid}), encoding="utf-8"
            )
            if os.name == "nt":
                with mock.patch(
                    "harness.cleanup.os.kill",
                    side_effect=AssertionError(
                        "Windows PID probe must not call os.kill"
                    ),
                ):
                    plan = plan_cleanup(self.repo, "soft", min_age_hours=0)
            else:
                plan = plan_cleanup(self.repo, "soft", min_age_hours=0)
            self.assertNotIn(str(active), {item["path"] for item in plan["remove"]})
            self.assertIsNone(process.poll())
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=10)

    @unittest.skipUnless(os.name == "nt", "Windows long-path cleanup")
    def test_soft_removes_a_run_with_paths_longer_than_max_path(self) -> None:
        """Проверить, что мягкая очистка удаляет директории запусков с путями длиннее MAX_PATH в Windows."""
        stale = self.repo / ".harness" / ".sandboxes" / "runs" / "long-path"
        nested = stale.joinpath(*(f"part-{index}-" + "x" * 54 for index in range(4)))
        long_file = nested / "payload.txt"
        self.assertGreater(len(str(long_file)), 260)
        long_nested = Path("\\\\?\\" + str(nested))
        long_nested.mkdir(parents=True)
        (long_nested / long_file.name).write_text("finished", encoding="utf-8")

        plan = plan_cleanup(self.repo, "soft", min_age_hours=0)
        result = apply_cleanup(self.repo, plan)

        self.assertFalse(result["failed"])
        self.assertFalse(stale.exists())

    def test_hard_cleans_sandboxes_cache_and_reports_and_requires_confirm(self) -> None:
        """Проверить, что жесткая очистка удаляет кэш и отчеты sandboxes и требует явного подтверждения confirm='HARD'."""
        sandboxes = self.repo / ".harness" / ".sandboxes"
        cache_item = sandboxes / "cache" / "repo_map" / "results"
        cache_item.mkdir(parents=True, exist_ok=True)
        (cache_item / "cached.json").write_text("{}", encoding="utf-8")
        registry = sandboxes / "cache" / "repo_map" / "parser_bundle" / "registry"
        registry.mkdir(parents=True)
        (registry / "bundle.lock").write_text("offline source", encoding="utf-8")

        reports_item = sandboxes / "reports" / "summary.html"
        reports_item.parent.mkdir(parents=True, exist_ok=True)
        reports_item.write_text("report", encoding="utf-8")

        soft_plan = plan_cleanup(self.repo, "soft", min_age_hours=0)
        self.assertNotIn(
            str(cache_item), {item["path"] for item in soft_plan["remove"]}
        )
        self.assertNotIn(
            str(reports_item), {item["path"] for item in soft_plan["remove"]}
        )

        hard_plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertIn(str(cache_item), {item["path"] for item in hard_plan["remove"]})
        self.assertIn(str(reports_item), {item["path"] for item in hard_plan["remove"]})

        with self.assertRaises(ValueError) as ctx:
            apply_cleanup(self.repo, hard_plan)
        self.assertIn("confirm='HARD'", str(ctx.exception))

        with self.assertRaises(ValueError) as ctx:
            apply_cleanup(self.repo, hard_plan, confirm="NO")
        self.assertIn("confirm='HARD'", str(ctx.exception))

        result = apply_cleanup(self.repo, hard_plan, confirm="HARD")
        self.assertFalse(result["failed"])
        self.assertFalse(cache_item.exists())
        self.assertTrue((registry / "bundle.lock").exists())
        self.assertFalse(reports_item.exists())

    def test_hard_keeps_active_and_dirty_worktree_then_removes_local_branch_only(
        self,
    ) -> None:
        """Проверить, что жесткая очистка сохраняет активные и измененные worktree и удаляет только локальную ветку."""
        remote = self.base / "origin.git"
        subprocess.run(
            ["git", "init", "--bare", str(remote)], check=True, capture_output=True
        )
        git(self.repo, "remote", "add", "origin", str(remote))
        git(self.repo, "push", "-u", "origin", "main")
        tree = self.repo / ".harness" / ".sandboxes" / "worktrees" / "issue-1-one"
        tree.parent.mkdir(parents=True)
        branch = "feature/issue-1-one"
        git(self.repo, "worktree", "add", "-b", branch, str(tree), "HEAD")
        unpushed = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertNotIn(str(tree), {item["path"] for item in unpushed["remove"]})
        git(self.repo, "push", "-u", "origin", branch)

        state = self.repo / ".harness" / "orchestration" / "state"
        records = state / "generations" / "generation-test" / "batches"
        records.mkdir(parents=True)
        (state / "ledger.json").write_text(
            json.dumps({"generation": "generation-test"}), encoding="utf-8"
        )
        batch = records / "batch-test.json"
        batch.write_text(
            json.dumps(
                {
                    "state": "awaiting-approval",
                    "worktree": ".harness/.sandboxes/worktrees/issue-1-one",
                }
            ),
            encoding="utf-8",
        )
        plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertNotIn(str(tree), {item["path"] for item in plan["remove"]})

        batch.write_text(
            json.dumps(
                {
                    "state": "completed",
                    "worktree": ".harness/.sandboxes/worktrees/issue-1-one",
                }
            ),
            encoding="utf-8",
        )
        (tree / "dirty.txt").write_text("keep", encoding="utf-8")
        plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertNotIn(str(tree), {item["path"] for item in plan["remove"]})

        (tree / "dirty.txt").unlink()
        git(self.repo, "push", "origin", "--delete", branch)
        git(
            self.repo,
            "update-ref",
            f"refs/remotes/origin/{branch}",
            git(self.repo, "rev-parse", branch),
        )
        stale_tracking = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertNotIn(str(tree), {item["path"] for item in stale_tracking["remove"]})
        git(self.repo, "push", "origin", branch)
        plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertIn(str(tree), {item["path"] for item in plan["remove"]})
        result = apply_cleanup(self.repo, plan, confirm="HARD")
        self.assertFalse(result["failed"])
        self.assertFalse(tree.exists())
        self.assertEqual(git(self.repo, "branch", "--list", branch), "")
        self.assertTrue(git(self.repo, "ls-remote", "--heads", "origin", branch))

    def _add_origin(self) -> None:
        """Подключить bare-remote origin и отправить на него main."""
        remote = self.base / "origin.git"
        subprocess.run(
            ["git", "init", "--bare", str(remote)], check=True, capture_output=True
        )
        git(self.repo, "remote", "add", "origin", str(remote))
        git(self.repo, "push", "-u", "origin", "main")

    def _worktrees_dir(self) -> Path:
        """Вернуть каталог управляемых worktree, создав его."""
        path = self.repo / ".harness" / ".sandboxes" / "worktrees"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _write_batch(self, tree: Path, state: str) -> None:
        """Записать batch-запись ledger для worktree с заданным состоянием."""
        orchestration = self.repo / ".harness" / "orchestration" / "state"
        records = orchestration / "generations" / "generation-test" / "batches"
        records.mkdir(parents=True, exist_ok=True)
        (orchestration / "ledger.json").write_text(
            json.dumps({"generation": "generation-test"}), encoding="utf-8"
        )
        (records / "batch-test.json").write_text(
            json.dumps(
                {
                    "batch_id": "batch-test",
                    "state": state,
                    "worktree": str(tree.relative_to(self.repo)),
                }
            ),
            encoding="utf-8",
        )

    def test_hard_keeps_a_non_terminal_batch_worktree_and_names_the_batch(
        self,
    ) -> None:
        """Проверить, что worktree нетерминального batch остаётся и план называет batch и состояние."""
        self._add_origin()
        tree = self._worktrees_dir() / "issue-2-two"
        branch = "feature/issue-2-two"
        git(self.repo, "worktree", "add", "-b", branch, str(tree), "HEAD")
        git(self.repo, "push", "-u", "origin", branch)
        for state in ("planned", "awaiting-approval"):
            with self.subTest(state=state):
                self._write_batch(tree, state)
                plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
                self.assertNotIn(str(tree), {item["path"] for item in plan["remove"]})
                self.assertIn(
                    {
                        "path": str(tree),
                        "reason": "referenced by an active batch",
                        "batch_id": "batch-test",
                        "state": state,
                    },
                    plan["skipped"],
                )

    def test_an_unavailable_runtime_is_named_as_the_reason_a_worktree_stays(
        self,
    ) -> None:
        """Проверить, что при недоступном runtime превью и факты worktree называют runtime."""
        self._add_origin()
        tree = self._worktrees_dir() / "issue-4-four"
        git(
            self.repo,
            "worktree",
            "add",
            "-b",
            "feature/issue-4-four",
            str(tree),
            "HEAD",
        )
        state = self.repo / ".harness" / "orchestration" / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "ledger.json").write_text(
            json.dumps({"version": STORE_LEDGER_VERSION}), encoding="utf-8"
        )
        inbox = self.repo / ".harness" / ".sandboxes" / "scratch" / "inbox"
        staged = inbox / "dispatch-unconfirmed.json"
        inbox.mkdir(parents=True)
        staged.write_text("{}", encoding="utf-8")
        reason = "runtime does not answer: start `harness-runtime serve --repo <repo>`"
        with mock.patch("harness.cleanup.RuntimeClient") as client:
            client.return_value.call.side_effect = RuntimeClientError(
                "runtime_unavailable",
                "offline",
                remedy="start runtime",
                domain="infrastructure",
            )
            plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
            facts = {fact.path: fact.reason for fact in worktree_facts(self.repo)}
            with self.assertRaisesRegex(ValueError, "runtime does not answer"):
                remove_worktree(self.repo, tree)
        self.assertIn(
            {"path": str(self._worktrees_dir()), "reason": reason}, plan["skipped"]
        )
        self.assertIn({"path": str(staged), "reason": reason}, plan["skipped"])
        self.assertEqual(facts[tree.resolve()], reason)
        self.assertEqual(
            REASONS_RU[reason],
            "runtime не отвечает: запустите `harness-runtime serve --repo <repo>`",
        )

    def test_every_unread_ledger_reason_has_a_russian_text(self) -> None:
        """Проверить, что у каждой причины непрочитанного ledger есть русский текст консоли."""
        for reason in (cleanup.LEDGER_UNAVAILABLE, cleanup.RUNTIME_UNAVAILABLE):
            with self.subTest(reason=reason):
                self.assertIn(reason, REASONS_RU)

    def test_hard_reports_the_batch_of_a_removed_worktree(self) -> None:
        """Проверить, что план и результат hard cleanup называют batch удалённого worktree."""
        self._add_origin()
        tree = self._worktrees_dir() / "issue-3-three"
        branch = "feature/issue-3-three"
        git(self.repo, "worktree", "add", "-b", branch, str(tree), "HEAD")
        git(self.repo, "push", "-u", "origin", branch)
        self._write_batch(tree, "completed")
        expected = {
            "kind": "worktree",
            "path": str(tree),
            "branch": branch,
            "batch_id": "batch-test",
            "state": "completed",
        }
        plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertIn(expected, plan["remove"])
        result = apply_cleanup(self.repo, plan, confirm="HARD")
        self.assertFalse(result["failed"])
        self.assertEqual(result["worktrees"], [expected])

    def _agent_worktree(self, name: str, branch: str) -> Path:
        """Создать worktree в каталоге агентского приложения и отправить его ветку на origin."""
        tree = self.repo / ".claude" / "worktrees" / name
        tree.parent.mkdir(parents=True, exist_ok=True)
        git(self.repo, "worktree", "add", "-b", branch, str(tree), "HEAD")
        git(self.repo, "push", "-u", "origin", branch)
        return tree

    def test_hard_removes_a_clean_pushed_worktree_of_the_agent_application(
        self,
    ) -> None:
        """Проверить, что hard cleanup удаляет worktree из `.claude/worktrees` и его ветку."""
        self._add_origin()
        branch = "feature/issue-5-five"
        tree = self._agent_worktree("feature+issue-5-five", branch)
        plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertIn(
            {"kind": "worktree", "path": str(tree), "branch": branch}, plan["remove"]
        )
        result = apply_cleanup(self.repo, plan, confirm="HARD")
        self.assertFalse(result["failed"])
        self.assertFalse(tree.exists())
        self.assertEqual(git(self.repo, "branch", "--list", branch), "")

    def test_hard_removes_an_empty_unregistered_worktree_directory(self) -> None:
        """Пустой каталог, который песочница сессии оставила после `worktree remove` (#1194)."""
        removed = self.repo / ".harness" / ".sandboxes" / "worktrees" / "issue-7-gone"
        removed.mkdir(parents=True)
        masks = self.repo / ".claude" / "worktrees" / ".claude"
        (masks / ".cc-writes").mkdir(parents=True)
        (masks / "settings.json").touch()
        kept = self.repo / ".harness" / ".sandboxes" / "worktrees" / "issue-8-files"
        kept.mkdir()
        (kept / "notes.md").write_text("keep me", encoding="utf-8")

        plan = plan_cleanup(self.repo, "hard", min_age_hours=0)

        residue = [item for item in plan["remove"] if item["kind"] == "residue"]
        self.assertEqual(
            residue,
            [
                {"kind": "residue", "path": str(removed)},
                {"kind": "residue", "path": str(masks)},
            ],
        )
        self.assertNotIn(str(kept), {item["path"] for item in plan["remove"]})
        result = apply_cleanup(self.repo, plan, confirm="HARD")
        self.assertFalse(result["failed"])
        self.assertFalse(removed.exists())
        self.assertFalse(masks.exists())
        self.assertEqual((kept / "notes.md").read_text(encoding="utf-8"), "keep me")

    def test_hard_keeps_an_empty_directory_that_a_live_sandbox_mounts(self) -> None:
        """Каталог, занятый точкой монтирования живой сессии, остаётся с причиной."""
        mounted = (
            self.repo / ".harness" / ".sandboxes" / "worktrees" / "issue-9-mounted"
        )
        mounted.mkdir(parents=True)
        real_ismount = os.path.ismount
        with mock.patch(
            "os.path.ismount",
            side_effect=lambda path: Path(path) == mounted or real_ismount(path),
        ):
            plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertNotIn(str(mounted), {item["path"] for item in plan["remove"]})
        self.assertIn(
            {"path": str(mounted), "reason": cleanup.SANDBOX_MOUNT}, plan["skipped"]
        )

    def test_hard_keeps_an_agent_worktree_on_a_branch_outside_the_pattern(self) -> None:
        """Проверить, что worktree субагента с веткой вне шаблона проекта остаётся."""
        self._add_origin()
        tree = self._agent_worktree("agent-a1", "worktree-agent-a1")
        plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertIn(
            {"path": str(tree), "reason": "unowned local branch"}, plan["skipped"]
        )

    def test_hard_keeps_a_locked_worktree(self) -> None:
        """Проверить, что заблокированный worktree живой сессии остаётся и причина названа."""
        self._add_origin()
        tree = self._agent_worktree("feature+issue-6-six", "feature/issue-6-six")
        git(self.repo, "worktree", "lock", str(tree))
        plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertIn(
            {"path": str(tree), "reason": "worktree is locked"}, plan["skipped"]
        )
        self.assertIn("worktree is locked", REASONS_RU)

    def _store_worktree(self) -> Path:
        """Создать worktree в репозитории, где authority — runtime store."""
        tree = self._worktrees_dir() / "issue-7-seven"
        git(
            self.repo,
            "worktree",
            "add",
            "-b",
            "feature/issue-7-seven",
            str(tree),
            "HEAD",
        )
        state = self.repo / ".harness" / "orchestration" / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "ledger.json").write_text(
            json.dumps({"version": STORE_LEDGER_VERSION}), encoding="utf-8"
        )
        return tree

    def test_the_runtime_removes_a_worktree_when_the_store_is_the_authority(
        self,
    ) -> None:
        """Проверить, что при runtime store удаление идёт через `worktree.remove`, а не через git."""
        tree = self._store_worktree()
        with mock.patch("harness.cleanup.RuntimeClient") as client:
            cleanup._remove_registered_worktree(self.repo, self.repo / ".harness", tree)
        call = client.return_value.call.call_args
        self.assertEqual(call.args, ("worktree.remove",))
        self.assertEqual(call.kwargs["payload"], {"path": str(tree)})
        self.assertEqual(call.kwargs["requires_minor"], 8)
        self.assertTrue(tree.exists())

    def test_git_removes_a_worktree_when_the_runtime_does_not_serve_the_operation(
        self,
    ) -> None:
        """Проверить, что runtime без `worktree.remove` оставляет удаление локальному git."""
        tree = self._store_worktree()
        for code in ("unknown_operation", "protocol_unsupported"):
            with self.subTest(code=code):
                if not tree.exists():
                    git(
                        self.repo, "worktree", "add", str(tree), "feature/issue-7-seven"
                    )
                with mock.patch("harness.cleanup.RuntimeClient") as client:
                    client.return_value.call.side_effect = RuntimeClientError(
                        code, "old runtime", remedy="update", domain="tooling"
                    )
                    cleanup._remove_registered_worktree(
                        self.repo, self.repo / ".harness", tree
                    )
                self.assertFalse(tree.exists())

    def test_a_refusal_of_the_runtime_keeps_the_worktree(self) -> None:
        """Проверить, что отказ runtime не подменяется локальным git и называет код ошибки."""
        tree = self._store_worktree()
        with mock.patch("harness.cleanup.RuntimeClient") as client:
            client.return_value.call.side_effect = RuntimeClientError(
                "invariant_violation",
                "git refused",
                remedy="commit the changes",
                domain="tooling",
            )
            with self.assertRaisesRegex(
                OSError, r"\[invariant_violation\] git refused"
            ):
                cleanup._remove_registered_worktree(
                    self.repo, self.repo / ".harness", tree
                )
        self.assertTrue(tree.exists())

    def test_hard_removes_clean_integration_worktree_only_when_pushed(self) -> None:
        """Проверить, что worktree с `integration/*` удаляется только после push на origin."""
        self._add_origin()
        tree = self._worktrees_dir() / "project-tracker"
        branch = "integration/project-tracker"
        git(self.repo, "worktree", "add", "-b", branch, str(tree), "HEAD")
        unpushed = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertNotIn(str(tree), {item["path"] for item in unpushed["remove"]})

        git(self.repo, "push", "-u", "origin", branch)
        self._write_batch(tree, "awaiting-approval")
        active = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertNotIn(str(tree), {item["path"] for item in active["remove"]})

        self._write_batch(tree, "completed")
        plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertIn(str(tree), {item["path"] for item in plan["remove"]})
        result = apply_cleanup(self.repo, plan, confirm="HARD")
        self.assertFalse(result["failed"])
        self.assertFalse(tree.exists())
        self.assertEqual(git(self.repo, "branch", "--list", branch), "")
        self.assertTrue(git(self.repo, "ls-remote", "--heads", "origin", branch))

    def test_hard_keeps_integration_worktree_with_unrelated_branch_name(self) -> None:
        """Проверить, что ветка вне `feature/issue-*` и `integration/*` не удаляется."""
        self._add_origin()
        tree = self._worktrees_dir() / "random"
        git(self.repo, "worktree", "add", "-b", "scratch/random", str(tree), "HEAD")
        git(self.repo, "push", "-u", "origin", "scratch/random")
        plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertNotIn(str(tree), {item["path"] for item in plan["remove"]})

    def test_hard_removes_clean_detached_worktree_only_when_head_is_on_origin(
        self,
    ) -> None:
        """Проверить, что чистый detached HEAD worktree удаляется только если коммит есть на origin."""
        self._add_origin()
        tree = self._worktrees_dir() / "review"
        git(self.repo, "worktree", "add", "--detach", str(tree), "HEAD")
        (tree / "local.txt").write_text("local", encoding="utf-8")
        git(tree, "add", "local.txt")
        git(tree, "commit", "-m", "test: local-only commit")
        local_only = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertNotIn(str(tree), {item["path"] for item in local_only["remove"]})

        git(
            self.repo,
            "push",
            "origin",
            f"{git(tree, 'rev-parse', 'HEAD')}:refs/heads/review",
        )
        git(self.repo, "fetch", "origin")
        (tree / "dirty.txt").write_text("keep", encoding="utf-8")
        dirty = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertNotIn(str(tree), {item["path"] for item in dirty["remove"]})

        (tree / "dirty.txt").unlink()
        newer = plan_cleanup(self.repo, "hard", min_age_hours=24 * 365)
        self.assertNotIn(str(tree), {item["path"] for item in newer["remove"]})
        self._write_batch(tree, "awaiting-approval")
        active = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertNotIn(str(tree), {item["path"] for item in active["remove"]})
        self._write_batch(tree, "completed")
        plan = plan_cleanup(self.repo, "hard", min_age_hours=0)
        self.assertIn(str(tree), {item["path"] for item in plan["remove"]})
        result = apply_cleanup(self.repo, plan, confirm="HARD")
        self.assertFalse(result["failed"])
        self.assertFalse(tree.exists())
        self.assertTrue(git(self.repo, "ls-remote", "--heads", "origin", "review"))

    def test_apply_cleanup_rejects_plan_outside_storage_root(self) -> None:
        """Проверить, что применение плана очистки отклоняет пути за пределами корня хранилища."""
        outside_file = self.repo / "outside.txt"
        outside_file.write_text("keep", encoding="utf-8")
        fake_plan = {
            "mode": "soft",
            "root": str(self.repo / ".harness"),
            "min_age_hours": 0.0,
            "remove": [{"kind": "file", "path": str(outside_file)}],
            "skipped": [],
        }
        with self.assertRaises(ValueError) as ctx:
            apply_cleanup(self.repo, fake_plan)  # type: ignore[arg-type]
        self.assertIn("cleanup plan changed", str(ctx.exception))
        self.assertTrue(outside_file.exists())

    def test_cleanup_preserves_standards_config_local_docs_and_lock(self) -> None:
        """Проверить, что soft/hard очистка не затрагивает .harness/standards* и standards-local.lock."""
        root = self.repo / ".harness"
        standards_config = root / "standards.json"
        local_doc = root / "standards" / "local" / "L01-custom.md"
        local_lock = root / "overlays" / "standards-local.lock"
        local_doc.parent.mkdir(parents=True, exist_ok=True)
        local_lock.parent.mkdir(parents=True, exist_ok=True)
        standards_config.write_text('{"languages": ["any"]}\n', encoding="utf-8")
        local_doc.write_text("# local standard\n", encoding="utf-8")
        local_lock.write_text('{"schema": 1}\n', encoding="utf-8")

        for mode in ("soft", "hard"):
            plan = plan_cleanup(self.repo, mode, min_age_hours=0)
            removed = {item["path"] for item in plan["remove"]}
            self.assertNotIn(str(standards_config), removed)
            self.assertNotIn(str(local_doc), removed)
            self.assertNotIn(str(local_lock), removed)
            apply_cleanup(self.repo, plan, confirm="HARD" if mode == "hard" else None)

        self.assertTrue(standards_config.is_file())
        self.assertTrue(local_doc.is_file())
        self.assertTrue(local_lock.is_file())


@unittest.skipIf(
    sys.platform == "win32",
    "the scripted podman is a #!/bin/sh wrapper that locks its state with fcntl.flock, "
    "which is POSIX-only",
)
class ContainerCleanupTests(unittest.TestCase):
    """Orphaned container resources of this repository, listed and removed only by harness-runtime.

    A real runtime serves a migrated store; its only engine is a scripted ``podman`` first on the
    runtime's ``PATH``, so no ``docker`` is ever asked (ADR 0022, section 5).
    """

    def setUp(self) -> None:
        """Подготовить репозиторий со store, docker-исполнителем, runtime и скриптованный podman."""
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.repo = (Path(self.temporary.name) / "repo").resolve()
        self.repo.mkdir()
        git(self.repo, "init", "-b", "main")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "test@example.invalid")
        (self.repo / ".gitignore").write_text("/.harness/\n", encoding="utf-8")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-m", "test: initial fixture")
        self.root = self.repo / ".harness"
        support.build_state(self.repo)
        migrated = support.migrate(self.repo)
        self.assertEqual(migrated.returncode, 0, migrated.stderr)
        self.write_config(
            {
                "extensions": {"runtime_access": "docker"},
                "access_policy": {"defaults": {"container": {"engine": "podman"}}},
            }
        )
        self.repository = str((self.repo / ".git").resolve())
        self.engine = ScriptedEngine(Path(self.temporary.name) / "engine")
        self.runtime = support.ServingRuntime(
            self.repo, env={"PATH": self.engine.path()}
        )
        self.addCleanup(self.runtime.stop)
        patcher = mock.patch.dict(os.environ, self.runtime.environ)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_config(self, config: dict[str, object]) -> None:
        """Записать orchestration.json проекта."""
        (self.root / "orchestration.json").write_text(
            json.dumps(config), encoding="utf-8"
        )

    def dispatch(
        self,
        number: int,
        worker: str = "exited",
        *,
        repository: str | None = None,
    ) -> str:
        """Добавить в движок worker, sidecar и сеть dispatch; вернуть id dispatch."""
        dispatch_id = f"dispatch-{number:04d}"
        labels = {
            "harness.dispatch": dispatch_id,
            "harness.repository": repository or self.repository,
        }
        name = f"harness-{dispatch_id}"
        self.engine.add_container(f"{number:02d}" * 32, name, labels, worker)
        self.engine.add_container(
            f"{number:02d}" * 31 + "aa", f"{name}-proxy", labels, "running"
        )
        self.engine.add_network(f"{number:02d}" * 31 + "bb", f"{name}-net", labels)
        return dispatch_id

    def planned(self) -> list[str]:
        """Имена ресурсов контейнеров в плане."""
        plan = plan_cleanup(self.repo, "soft", min_age_hours=0)
        return [
            item["path"]
            for item in plan["remove"]
            if item["kind"] in {"container", "network"}
        ]

    def skipped(self) -> dict[str, str]:
        """Причины пропуска по имени."""
        plan = plan_cleanup(self.repo, "soft", min_age_hours=0)
        return {item["path"]: item["reason"] for item in plan["skipped"]}

    def test_an_orphan_of_this_repository_is_planned_and_a_foreign_one_never(
        self,
    ) -> None:
        """Проверить, что в план попадает только сирота этого репозитория, по порядку worker, sidecar, сеть."""
        own = self.dispatch(1)
        self.dispatch(2, repository="/elsewhere/.git")

        self.assertEqual(
            self.planned(),
            [f"harness-{own}", f"harness-{own}-proxy", f"harness-{own}-net"],
        )
        self.assertEqual(self.skipped(), {})
        self.assertTrue(all(call[0] == "podman" for call in self.engine.calls()))

    def test_a_worker_that_is_not_stopped_protects_its_whole_dispatch(self) -> None:
        """Проверить, что живой worker защищает все ресурсы dispatch и cleanup его не останавливает."""
        live = self.dispatch(1, worker="running")

        self.assertEqual(self.planned(), [])
        self.assertIn("podman stop", self.skipped()[f"harness-{live}"])
        result = apply_cleanup(
            self.repo, plan_cleanup(self.repo, "soft", min_age_hours=0)
        )
        self.assertEqual(result["removed"], [])
        self.assertEqual(self.engine.removals(), [])

    def test_apply_removes_the_orphans_with_podman_and_a_repeat_finds_nothing(
        self,
    ) -> None:
        """Проверить удаление сирот через runtime, только podman и безопасность повторного запуска."""
        own = self.dispatch(1)
        foreign = self.dispatch(2, repository="/elsewhere/.git")
        plan = plan_cleanup(self.repo, "soft", min_age_hours=0)

        result = apply_cleanup(self.repo, plan)

        self.assertEqual(result["failed"], [])
        self.assertEqual(
            result["removed"],
            [f"harness-{own}", f"harness-{own}-proxy", f"harness-{own}-net"],
        )
        names = {item["name"] for item in self.engine.state()["objects"].values()}
        self.assertEqual(
            names,
            {
                f"harness-{foreign}",
                f"harness-{foreign}-proxy",
                f"harness-{foreign}-net",
            },
        )
        self.assertTrue(all(call[0] == "podman" for call in self.engine.calls()))
        self.assertFalse(any("volume" in call for call in self.engine.calls()))
        again = plan_cleanup(self.repo, "soft", min_age_hours=0)
        self.assertEqual(again["remove"], [])

    def test_apply_refuses_a_plan_that_changed_after_the_preview(self) -> None:
        """Проверить, что изменившийся набор ресурсов или состояние worker требуют нового просмотра."""
        self.dispatch(1)
        plan = plan_cleanup(self.repo, "soft", min_age_hours=0)
        self.engine.update(
            lambda state: state["objects"]["01" * 32].update(status="running")
        )

        with self.assertRaises(ValueError) as refused:
            apply_cleanup(self.repo, plan)

        self.assertIn("cleanup plan changed", str(refused.exception))
        self.assertEqual(self.engine.removals(), [])

    def test_a_project_without_the_docker_executor_never_reaches_the_engine(
        self,
    ) -> None:
        """Проверить, что без выбранного docker-исполнителя runtime и движок не опрашиваются."""
        self.dispatch(1)
        self.write_config({})

        plan = plan_cleanup(self.repo, "soft", min_age_hours=0)

        self.assertEqual(plan["remove"], [])
        self.assertEqual(self.engine.calls(), [])

    def test_an_unavailable_engine_or_runtime_plans_nothing(self) -> None:
        """Проверить пропуск при недоступном движке и недоступном runtime."""
        self.dispatch(1)
        self.engine.update(lambda state: state["failures"].update(ps="cannot connect"))
        plan = plan_cleanup(self.repo, "soft", min_age_hours=0)
        skipped = {item["path"]: item["reason"] for item in plan["skipped"]}
        self.assertIn("engine_unavailable", skipped["container resources"])
        self.assertFalse(
            any(item["kind"] in {"container", "network"} for item in plan["remove"])
        )

        self.runtime.stop()
        # Transport deadlines are covered by runtime_client tests. Here only the
        # cleanup response to an unavailable runtime belongs to the contract.
        with mock.patch("harness.cleanup.RuntimeClient") as client:
            client.return_value.call.side_effect = RuntimeClientError(
                "runtime_unavailable",
                "offline",
                remedy="start runtime",
                domain="infrastructure",
            )
            plan = plan_cleanup(self.repo, "soft", min_age_hours=0)
        skipped = {item["path"]: item["reason"] for item in plan["skipped"]}
        self.assertIn("runtime_unavailable", skipped["container resources"])
        self.assertFalse(
            any(item["kind"] in {"container", "network"} for item in plan["remove"])
        )


if __name__ == "__main__":
    unittest.main()


class StoreCleanupTests(unittest.TestCase):
    """Dispatch inputs are kept while a served runtime store still waits for their report."""

    def setUp(self) -> None:
        """Подготовить репозиторий, чей мигрированный store обслуживает runtime."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = (Path(temporary.name) / "repo").resolve()
        self.repo.mkdir()
        git(self.repo, "init", "-b", "main")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "test@example.invalid")
        (self.repo / ".gitignore").write_text("/.harness/\n", encoding="utf-8")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-m", "test: initial fixture")
        support.build_state(self.repo)
        migrated = support.migrate(self.repo)
        self.assertEqual(migrated.returncode, 0, migrated.stderr)
        runtime = support.ServingRuntime(self.repo)
        self.addCleanup(runtime.stop)
        patcher = mock.patch.dict(os.environ, runtime.environ)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_soft_keeps_inputs_of_the_dispatch_the_store_still_waits_for(self) -> None:
        reported, pending = support.DISPATCH_IDS
        sandboxes = self.repo / ".harness" / ".sandboxes"
        inbox = sandboxes / "scratch" / "inbox"
        runs = sandboxes / "runs"
        inbox.mkdir(parents=True)
        runs.mkdir()
        for dispatch_id in (reported, pending):
            (inbox / f"{dispatch_id}.json").write_text("{}", encoding="utf-8")
            (runs / f"review-context-{dispatch_id}.json").write_text(
                "{}", encoding="utf-8"
            )

        plan = plan_cleanup(self.repo, "soft", min_age_hours=0)

        removed = {item["path"] for item in plan["remove"]}
        self.assertIn(str(inbox / f"{reported}.json"), removed)
        self.assertIn(str(runs / f"review-context-{reported}.json"), removed)
        self.assertNotIn(str(inbox / f"{pending}.json"), removed)
        self.assertNotIn(str(runs / f"review-context-{pending}.json"), removed)
        self.assertIn(
            {
                "path": str(inbox / f"{pending}.json"),
                "reason": f"staged report is pending for dispatch {pending}",
            },
            plan["skipped"],
        )
        self.assertIn(
            {
                "path": str(runs / f"review-context-{pending}.json"),
                "reason": f"review context is pending for dispatch {pending}",
            },
            plan["skipped"],
        )
