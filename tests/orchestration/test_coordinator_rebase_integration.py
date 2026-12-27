"""Coordinator rebase, rebaser, conflict resolution, integration, and publication tests."""

from __future__ import annotations
import hashlib
import json
import os
import unittest
from typing import cast
from unittest import mock
from harness.orchestration import (
    coordinator,
    operation_access,
    operational_guards,
)
from harness.orchestration.core import git_utils, utils
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.ledger import (
    ledger_ops,
)
from harness.orchestration.workflow import (
    commit_plan,
    decisions,
    dispatch,
    history,
    supersede,
)
from .legacy_state import file_ledger_source

from tests.orchestration._coordinator_harness import (
    TOOLING_BLOCKER,
    CoordinatorRetryRoutingBase,
    _git,
    _ns,
)


class CoordinatorRebaseIntegrationTests(CoordinatorRetryRoutingBase):
    def test_batch_create_refuses_a_branch_that_starts_below_the_integration_tip(
        self,
    ) -> None:
        """The integration tip moves one commit ahead after the issue worktree is created and
        before `batch create`. The batch would pin that tip as its base and count the upstream
        file as a change of the ticket, so `batch create` refuses with a typed error and writes
        no batch. The remedy names the fast-forward; after it the batch starts on the tip."""
        _git(
            self.repo,
            "worktree",
            "add",
            "-b",
            self.branch,
            str(self.worktree),
            "master",
        )
        start = _git(self.worktree, "rev-parse", "HEAD")
        upstream = self._push_upstream()

        code, out, err = self._batch_create_cli()

        self.assertEqual((code, out), (2, ""))
        self.assertIn("ERROR: branch_start_missing_base: ", err)
        self.assertIn(start, err)
        self.assertIn(f"git -C {self.worktree} merge --ff-only {upstream}", err)

        _git(self.worktree, "merge", "--ff-only", upstream)
        code, out, err = self._batch_create_cli()

        self.assertEqual((code, err), (0, ""))
        record = self._batch_record(json.loads(out)["batch_id"])
        self.assertEqual(
            (record["branch_start_commit"], record["integration_base_commit"]),
            (upstream, upstream),
        )
        code, out, _ = self._coordinator_cli("batch", "list")
        self.assertEqual(
            (code, [item["batch_id"] for item in json.loads(out)["batches"]]),
            (0, [record["batch_id"]]),
        )

    @file_ledger_source
    def test_publish_of_a_batch_on_a_branch_with_earlier_commits_lists_only_its_own_files(
        self,
    ) -> None:
        batch_id, candidate, changed = self._rerun_batch_candidate()
        self._decide(batch_id, "accept")
        self._assess(batch_id, candidate, changed)
        self._accepted_review_and_qa(batch_id, candidate)
        brief = self._dispatch(
            batch_id, "developer", purpose="publish", candidate=candidate
        )["brief"]

        published = coordinator.publish_dispatch(
            self._args(dispatch=brief["dispatch_id"], remote="origin")
        )

        report = json.loads(
            self._stored(published["report"]).read_text(encoding="utf-8")
        )
        self.assertEqual(report["changed_files"], ["services/new.py"])

    @file_ledger_source
    def test_publish_verifies_the_pinned_plan_and_reports_the_evidence(self) -> None:
        _, brief, candidate = self._publish_brief_under(
            {"defaults": {"mode": "inherit"}}
        )

        published = coordinator.publish_dispatch(
            self._args(dispatch=brief["dispatch_id"], remote="origin")
        )

        self.assertEqual(published["candidate_commit"], candidate)
        self.assertEqual(published["access"]["status"], "verified")
        self.assertEqual(
            published["access"]["plan_digest"], brief["runtime_access"]["plan_digest"]
        )

    @unittest.skipIf(os.name == "nt", "POSIX symlinks without Developer Mode")
    @file_ledger_source
    def test_publish_refuses_a_batch_commit_that_changes_a_discovery_link(self) -> None:
        link = self.repo / ".claude/skills"
        link.parent.mkdir()
        os.symlink("../.harness/skills", link, target_is_directory=True)
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "discovery link")
        _git(self.repo, "push", "origin", "master")
        developer_commit = self._developer_commit

        def switch_and_restore(name: str) -> tuple[str, list[str]]:
            # A later commit restores the link: the refusal reads every commit, not the net diff.
            worker_link = self.worktree / ".claude/skills"
            worker_link.unlink()
            os.symlink("/elsewhere/skills", worker_link, target_is_directory=True)
            developer_commit(name)
            worker_link.unlink()
            os.symlink("../.harness/skills", worker_link, target_is_directory=True)
            _git(self.worktree, "add", "-A")
            _git(self.worktree, "commit", "-m", "fix: restore the discovery link")
            candidate = _git(self.worktree, "rev-parse", "HEAD")
            base = self._batch_record(self.batch_id)["base_commit"]
            return candidate, git_utils._changed_files_between(
                self.repo, base, candidate
            )

        developer_report = self._developer_report

        def report_both_commits(
            brief: JsonObject, candidate: str, changed: list[str], **overrides: object
        ) -> JsonObject:
            base = self._batch_record(self.batch_id)["base_commit"]
            commits = git_utils._commits_between(self.repo, base, candidate)
            entry = brief["commit_plan"][0]["id"]
            return developer_report(
                brief,
                candidate,
                changed,
                commit_map=[
                    {"commit_sha": sha, "plan_entry_id": entry} for sha in commits
                ],
                dod_coverage=[{"dod_item": 1, "commits": commits}],
                divergence_justification="the second commit restores the discovery link",
                **overrides,
            )

        with (
            mock.patch.object(self, "_developer_commit", switch_and_restore),
            mock.patch.object(self, "_developer_report", report_both_commits),
        ):
            _, brief, candidate = self._publish_brief_under(None)

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            coordinator.publish_dispatch(
                self._args(dispatch=brief["dispatch_id"], remote="origin")
            )

        self.assertIn(".claude/skills", str(refused.exception))
        self.assertIn("restore the discovery link", refused.exception.remedy)
        self._assert_nothing_published(brief, "origin", candidate)

    @file_ledger_source
    def test_publish_stops_before_the_push_when_the_remote_host_is_not_approved(
        self,
    ) -> None:
        _, brief, candidate = self._publish_brief_under(
            {"defaults": {"mode": "inherit", "network": {"hosts": ["github.com"]}}}
        )
        _git(self.repo, "remote", "add", "mirror", "git@example.invalid:o/r.git")

        with self.assertRaises(operation_access.OperationAccessError) as refused:
            coordinator.publish_dispatch(
                self._args(dispatch=brief["dispatch_id"], remote="mirror")
            )

        self.assertEqual(refused.exception.evidence["status"], "denied")
        self.assertIn("example.invalid", refused.exception.remedy)
        self._assert_nothing_published(brief, "origin", candidate)

    @file_ledger_source
    def test_publish_stops_before_the_push_when_the_remote_is_unreachable(self) -> None:
        _, brief, candidate = self._publish_brief_under(
            {"defaults": {"mode": "inherit"}}
        )
        _git(self.repo, "remote", "add", "gone", str(self.tmp / "gone.git"))

        with self.assertRaises(operation_access.OperationAccessError) as refused:
            coordinator.publish_dispatch(
                self._args(dispatch=brief["dispatch_id"], remote="gone")
            )

        self.assertEqual(refused.exception.evidence["status"], "unverified")
        self._assert_nothing_published(brief, "origin", candidate)

    @file_ledger_source
    def test_publish_uses_the_pinned_plan_not_a_later_config_edit(self) -> None:
        _, brief, candidate = self._publish_brief_under(
            {"defaults": {"mode": "inherit"}}
        )
        (self.repo / ".harness/orchestration.json").write_text(
            json.dumps({"access_policy": {"defaults": {"mode": "unsandboxed"}}}),
            encoding="utf-8",
        )

        published = coordinator.publish_dispatch(
            self._args(dispatch=brief["dispatch_id"], remote="origin")
        )

        self.assertEqual(published["access"]["mode"], "inherit")
        self.assertEqual(published["candidate_commit"], candidate)

    @file_ledger_source
    def test_publish_classifies_a_remote_that_refuses_the_push(self) -> None:
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("a privileged process is not denied by file permissions")
        if os.name == "nt":
            self.skipTest("Windows does not deny writes by POSIX mode bits")
        _, brief, candidate = self._publish_brief_under(None)
        origin = self.tmp / "origin.git"
        paths = [origin, *origin.rglob("*")]
        modes = {path: path.stat().st_mode & 0o7777 for path in paths}
        for path in paths:
            path.chmod(modes[path] & ~0o222)
        try:
            with self.assertRaises(git_utils.GitAccessError) as refused:
                coordinator.publish_dispatch(
                    self._args(dispatch=brief["dispatch_id"], remote="origin")
                )
        finally:
            for path in paths:
                path.chmod(modes[path])

        self.assertEqual(refused.exception.category, git_utils.REMOTE_DENIED)
        self._assert_nothing_published(brief, "origin", candidate)

    @file_ledger_source
    def test_publish_infrastructure_blocker_retries_a_new_publish_on_the_same_candidate(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._accepted_review_and_qa(batch["batch_id"], candidate)
        first = self._reported_publish(
            batch["batch_id"], candidate, "remote unreachable"
        )

        decided = self._decide(batch["batch_id"], "retry", reason_category="transport")

        routing = self._assert_route(
            decided,
            role="publish",
            action="publish",
            category="transport",
            candidate=candidate,
            route="same-candidate-rerun",
        )
        self.assertEqual(routing["previous_role"], "publish")
        self.assertFalse(decided.get("retry_candidate_required"))
        second = self._dispatch(
            batch["batch_id"], "developer", purpose="publish", candidate=candidate
        )
        self.assertNotEqual(second["dispatch_id"], first["dispatch_id"])
        self.assertEqual(second["brief"]["candidate_commit"], candidate)
        published = coordinator.publish_dispatch(
            self._args(dispatch=second["dispatch_id"], remote="origin")
        )
        self.assertEqual(published["candidate_commit"], candidate)
        self.assertEqual(
            self._decide(batch["batch_id"], "accept")["state"], "completed"
        )

    def test_publish_that_needs_a_new_candidate_routes_to_developer_retry(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._accepted_review_and_qa(batch["batch_id"], candidate)
        self._reported_publish(
            batch["batch_id"], candidate, "push rejected: candidate must be rebased"
        )

        decided = self._decide(
            batch["batch_id"], "retry", reason_category="candidate-change"
        )

        self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="candidate-change",
            candidate=candidate,
            route="developer-retry",
        )
        self.assertTrue(decided["retry_candidate_required"])

    def test_a_start_commit_on_the_integration_base_starts_an_initial_developer(
        self,
    ) -> None:
        source, candidate = self._abandoned_batch()

        batch = self._supersede(source)
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )

        link = batch["supersedes"]
        self.assertEqual(
            (link["start_commit"], link["rebase_target_commit"], batch["next_action"]),
            (candidate, None, "developer"),
        )
        routing = batch["coordinator_decisions"][0]["routing"]
        self.assertEqual(
            (routing["candidate_commit"], routing["rebase_target_commit"]),
            (candidate, None),
        )
        preflight = self._developer_preflight(batch["batch_id"])
        self.assertEqual(
            (preflight["candidate_sha"], preflight["preview_brief"]["snapshot_commit"]),
            (candidate, candidate),
        )
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self.assertEqual(
            (
                brief["snapshot_commit"],
                brief["candidate_commit"],
                brief["rebase_target_commit"],
                brief["transition"]["next_action"],
            ),
            (candidate, None, None, "developer"),
        )
        freshness = history._context_package_freshness(
            self.repo,
            ledger_ops._state_root(self._args(), self.repo),
            self._batch_record(batch["batch_id"]),
            context_package_id=brief["context_package_id"],
        )
        self.assertEqual((freshness or {}).get("current_candidate_commit"), candidate)
        self.assertEqual((freshness or {}).get("status"), "fresh")
        self._start(brief["dispatch_id"])
        fix, changed = self._developer_commit("fix")
        self._submit(
            brief["dispatch_id"],
            self._superseding_initial_report(brief, candidate, fix, changed),
        )
        accepted = self._decide(batch["batch_id"], "accept")

        self.assertEqual(accepted["next_action"], "risk-assessment")
        self.assertTrue(git_utils._git_is_ancestor(self.repo, candidate, fix))

    def test_a_start_commit_off_the_moved_base_takes_the_in_retry_rebase_route(
        self,
    ) -> None:
        source, candidate = self._abandoned_batch()
        old_base = self._batch_record(source)["integration_base_commit"]
        upstream = self._push_upstream()

        batch = self._supersede(source)
        coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )

        link = batch["supersedes"]
        self.assertEqual(
            (
                batch["integration_base_commit"],
                link["start_commit"],
                link["rebase_target_commit"],
                batch["next_action"],
            ),
            (upstream, candidate, upstream, "developer-retry"),
        )
        proposal = self._propose(batch["batch_id"], "developer")
        self.assertEqual(proposal["transition"]["rebase_target_sha"], upstream)
        with self.assertRaises(coordinator.CoordinatorError) as policy:
            coordinator.create_dispatch(
                self._args(
                    transition_digest=None,
                    **self._proposal_fields(
                        batch["batch_id"], "developer", "work", None
                    ),
                    approved_by=None,
                    approved_at=None,
                )
            )
        self.assertIn("--approved-by", policy.exception.remedy)
        retry = self._dispatch(
            batch["batch_id"], "developer", digest=proposal["transition_digest"]
        )["brief"]
        self.assertEqual(
            (
                retry["snapshot_commit"],
                retry["rebase_target_commit"],
                retry["transition"]["next_action"],
                retry["carried_items"],
            ),
            (candidate, upstream, "developer-retry", {}),
        )
        self._start(retry["dispatch_id"])
        originals = _git(
            self.worktree, "rev-list", "--reverse", f"{old_base}..{candidate}"
        ).splitlines()
        copies = self._rebase_onto(candidate, upstream)
        fix, _ = self._developer_commit("fix")
        changed = git_utils._changed_files_between(self.repo, upstream, fix)
        submitted = self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                fix,
                changed,
                commit_map=[
                    *self._rebased_map(originals, copies),
                    {"commit_sha": fix, "plan_entry_id": retry["commit_plan"][0]["id"]},
                ],
            ),
        )
        check = submitted["rebase_check"]
        self.assertEqual(
            (
                check["rebase_target_commit"],
                check["previous_base_commit"],
                [pair["patch_id_match"] for pair in check["rebased"]],
            ),
            (upstream, old_base, [True] * len(originals)),
        )
        accepted = self._decide(batch["batch_id"], "accept")
        self.assertEqual(
            (accepted["integration_base_commit"], accepted["next_action"]),
            (upstream, "risk-assessment"),
        )
        self.assertEqual(decisions._developer_retry_count(accepted), 0)
        self._assess(batch["batch_id"], fix, changed)
        review = self._dispatch(batch["batch_id"], "code-review", candidate=fix)[
            "brief"
        ]
        self.assertEqual(
            (review["candidate_commit"], review["delta_review_scope"]), (fix, None)
        )

    def test_a_superseding_rebase_target_always_needs_an_explicit_approval(
        self,
    ) -> None:
        args = _ns(approved_by=None, approved_at=None)
        batch: JsonObject = {"allowed_paths": ["**"], "dispatches": []}
        for policy in ("milestone", "low_risk"):
            with self.subTest(policy=policy):
                settings = {**batch, "approval_policy": policy}
                config_ = {"low_risk_paths": ["**"]}
                self.assertEqual(
                    dispatch._dispatch_approval_mode(
                        args, settings, config_, "developer", "work", None, None
                    ),
                    f"policy:{policy}",
                )
                with self.assertRaises(coordinator.CoordinatorError) as raised:
                    dispatch._dispatch_approval_mode(
                        args, settings, config_, "developer", "work", None, "a" * 40
                    )
                self.assertIn("--approved-by", raised.exception.remedy)
        # Only `auto`, chosen by the project config as well as the batch, approves it (#643);
        # without the config it approves no transition at all.
        settings = {**batch, "approval_policy": "auto"}
        for target in (None, "a" * 40):
            with self.subTest(policy="auto", target=target):
                with self.assertRaises(coordinator.CoordinatorError) as raised:
                    dispatch._dispatch_approval_mode(
                        args,
                        settings,
                        {"low_risk_paths": ["**"]},
                        "developer",
                        "work",
                        None,
                        target,
                    )
                self.assertIn("--approved-by", raised.exception.remedy)
                self.assertEqual(
                    dispatch._dispatch_approval_mode(
                        args,
                        settings,
                        {"approval_policy": "auto"},
                        "developer",
                        "work",
                        None,
                        target,
                    ),
                    "policy:auto",
                )

    def test_a_retry_before_the_rebase_keeps_the_superseding_rebase_target(
        self,
    ) -> None:
        source, candidate = self._abandoned_batch()
        upstream = self._push_upstream()
        batch_id = cast(str, self._supersede(source)["batch_id"])
        coordinator.approve_batch(self._args(batch=batch_id, **self._approval()))
        first = self._dispatch(batch_id, "developer")["brief"]
        self._start(first["dispatch_id"])
        self._submit(
            first["dispatch_id"],
            self._developer_report(
                first,
                candidate,
                [],
                commit_map=[],
                outcome="blocked",
                blockers={
                    "status": "present",
                    "details": "the rebase needs a decision on a conflict",
                },
            ),
        )
        self._decide(batch_id, "retry", reason_category="code")

        second = self._dispatch(batch_id, "developer")["brief"]

        self.assertEqual(
            (
                second["snapshot_commit"],
                second["rebase_target_commit"],
                second["transition"]["next_action"],
            ),
            (candidate, upstream, "developer-retry"),
        )
        self.assertEqual(
            supersede.developer_next_action(self._batch_record(batch_id)), "developer"
        )

    def test_an_architect_accept_in_a_superseding_batch_routes_to_the_rebase(
        self,
    ) -> None:
        source, candidate = self._abandoned_batch()
        upstream = self._push_upstream()
        batch_id = cast(
            str,
            self._supersede(
                source,
                definition_of_done=["route retries by cause", "log the chosen route"],
            )["batch_id"],
        )
        coordinator.approve_batch(self._args(batch=batch_id, **self._approval()))
        architect = self._dispatch(batch_id, "architect")["brief"]
        self.assertEqual(architect["snapshot_commit"], candidate)
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )

        accepted = self._decide(batch_id, "accept")

        self.assertEqual(accepted["next_action"], "developer-retry")
        retry = self._dispatch(batch_id, "developer")["brief"]
        self.assertEqual(
            (retry["snapshot_commit"], retry["rebase_target_commit"]),
            (candidate, upstream),
        )
        self.assertEqual(
            [entry["id"] for entry in retry["commit_plan"]],
            [
                entry["id"]
                for entry in commit_plan.default_plan(
                    accepted["definition_of_done"], ["**"]
                )
            ],
        )

    # 4. read-only retry idempotency

    def test_the_brief_records_an_idempotency_key_only_for_read_only_roles_and_publish(
        self,
    ) -> None:
        batch = self._create_batch()
        architect = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )
        self._decide(batch["batch_id"], "accept")
        developer = self._dispatch(batch["batch_id"], "developer")["brief"]

        self.assertRegex(architect["retry_idempotency_key"], r"^[0-9a-f]{64}$")
        self.assertIsNone(developer["retry_idempotency_key"])

    def test_rebase_report_applies_initial_rules_from_the_rebase_target(self) -> None:
        batch_id = self._plan_batch(["one", "two"])["batch_id"]
        self._accepted_architect(batch_id)
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        commits, changed = self._commits("a", "b")
        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                commits[-1],
                changed,
                commit_map=self._commit_map(list(zip(commits, brief["commit_plan"]))),
            ),
        )
        self._decide(batch_id, "accept")
        self._assess(batch_id, commits[-1], changed)
        (self.repo / "upstream.txt").write_text("upstream\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "upstream")
        _git(self.repo, "push", "origin", "master")
        upstream = _git(self.repo, "rev-parse", "HEAD")
        self._edit_batch(
            batch_id,
            next_action="developer",
            required_next_role="developer",
            retry_candidate_required=True,
            base_rebase_required=True,
            rebase_target_commit=upstream,
        )

        rebase = self._dispatch(batch_id, "developer")["brief"]
        self.assertEqual(rebase["transition"]["next_action"], "developer")
        self._start(rebase["dispatch_id"])
        _git(self.worktree, "rebase", "master")
        rebased = _git(self.worktree, "rev-list", "--reverse", f"{upstream}..HEAD")
        first, second = rebased.splitlines()
        changed = git_utils._changed_files_between(self.repo, upstream, second)
        plan = rebase["commit_plan"]
        merged = self._commit_map(
            [(first, plan[0]), (first, plan[1]), (second, plan[1])]
        )
        divergence = {
            "dod_coverage": [
                {"dod_item": 1, "commits": [first]},
                {"dod_item": 2, "commits": [first, second]},
            ],
            "divergence_justification": "the rebase kept both commits; the first one touches both items",
        }

        with self.assertRaisesRegex(coordinator.CoordinatorError, "no dod_coverage"):
            self._submit(
                rebase["dispatch_id"],
                self._developer_report(rebase, second, changed, commit_map=merged),
            )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "names commits this dispatch did not create"
        ):
            self._submit(
                rebase["dispatch_id"],
                self._developer_report(
                    rebase,
                    second,
                    changed,
                    commit_map=[*merged, *self._commit_map([(upstream, plan[0])])],
                    **divergence,
                ),
            )
        self._submit(
            rebase["dispatch_id"],
            self._developer_report(
                rebase, second, changed, commit_map=merged, **divergence
            ),
        )
        decided = self._decide(batch_id, "accept")

        self.assertEqual(decided["integration_base_commit"], upstream)
        self.assertFalse(decided["base_rebase_required"])

    def test_a_retry_of_a_rebase_report_may_rebuild_history_onto_the_rebase_target(
        self,
    ) -> None:
        batch_id = self._plan_batch(["one", "two"])["batch_id"]
        self._accepted_architect(batch_id)
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        commits, changed = self._commits("a", "b")
        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                commits[-1],
                changed,
                commit_map=self._commit_map(list(zip(commits, brief["commit_plan"]))),
            ),
        )
        self._decide(batch_id, "accept")
        self._assess(batch_id, commits[-1], changed)
        (self.repo / "upstream.txt").write_text("upstream\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-m", "upstream")
        _git(self.repo, "push", "origin", "master")
        upstream = _git(self.repo, "rev-parse", "HEAD")
        self._edit_batch(
            batch_id,
            next_action="developer",
            required_next_role="developer",
            retry_candidate_required=True,
            base_rebase_required=True,
            rebase_target_commit=upstream,
        )
        rebase = self._dispatch(batch_id, "developer")["brief"]
        self._start(rebase["dispatch_id"])
        _git(self.worktree, "rebase", "master")
        first, second = _git(
            self.worktree, "rev-list", "--reverse", f"{upstream}..HEAD"
        ).splitlines()
        plan = rebase["commit_plan"]
        self._submit(
            rebase["dispatch_id"],
            self._developer_report(
                rebase,
                second,
                git_utils._changed_files_between(self.repo, upstream, second),
                commit_map=self._commit_map([(first, plan[0]), (second, plan[1])]),
            ),
        )
        self._decide(batch_id, "retry", reason_category="code")
        retry = self._dispatch(batch_id, "developer")["brief"]
        self.assertEqual(retry["snapshot_commit"], second)
        self._start(retry["dispatch_id"])
        (self.worktree / "services" / "b.py").write_text(
            "VALUE = 'rebuilt'\n", encoding="utf-8"
        )
        _git(self.worktree, "add", "-A")
        _git(self.worktree, "commit", "--amend", "--no-edit")
        rebuilt = _git(self.worktree, "rev-parse", "HEAD")
        self.assertFalse(git_utils._git_is_ancestor(self.repo, second, rebuilt))

        submitted = self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                rebuilt,
                git_utils._changed_files_between(self.repo, upstream, rebuilt),
                commit_map=self._commit_map([(first, plan[0]), (rebuilt, plan[1])]),
            ),
        )

        self.assertEqual(submitted["state"], "reported")

    def test_a_retry_of_a_rebase_report_is_measured_from_the_target_and_accept_pins_it(
        self,
    ) -> None:
        batch_id, upstream, rebase, rebased = self._stale_base_rebase_report()
        # The legacy stale-base rebase is measured from the batch target, never from a brief target.
        self.assertIsNone(rebase["rebase_target_commit"])
        self.assertNotIn("rebase_target_sha", rebase["transition"])
        pinned = self._batch_record(batch_id)["integration_base_commit"]
        decided = self._decide(batch_id, "retry", reason_category="code")
        retry = self._dispatch(batch_id, "developer")["brief"]
        # The rebased candidate already contains the tip: no rebase target is proposed.
        self.assertEqual(self._routing(decided)["route"], "developer-retry")
        self.assertIsNone(retry["rebase_target_commit"])
        self._start(retry["dispatch_id"])
        (self.worktree / "services" / "b.py").write_text(
            "VALUE = 'rebuilt'\n", encoding="utf-8"
        )
        _git(self.worktree, "add", "-A")
        _git(self.worktree, "commit", "--amend", "--no-edit")
        rebuilt = _git(self.worktree, "rev-parse", "HEAD")
        plan = retry["commit_plan"]
        commit_map = self._commit_map([(rebased[0], plan[0]), (rebuilt, plan[1])])

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "changed_files must exactly match commit_sha"
        ):
            self._submit(
                retry["dispatch_id"],
                self._developer_report(
                    retry,
                    rebuilt,
                    git_utils._changed_files_between(self.repo, pinned, rebuilt),
                    commit_map=commit_map,
                ),
            )
        changed = git_utils._changed_files_between(self.repo, upstream, rebuilt)
        self._submit(
            retry["dispatch_id"],
            self._developer_report(retry, rebuilt, changed, commit_map=commit_map),
        )
        accepted = self._decide(batch_id, "accept")

        self.assertEqual(accepted["integration_base_commit"], upstream)
        self.assertFalse(accepted["base_rebase_required"])
        self.assertNotIn("rebase_target_commit", accepted)
        self._assess(batch_id, rebuilt, changed)
        review = self._dispatch(batch_id, "code-review", candidate=rebuilt)["brief"]
        self.assertEqual(review["candidate_commit"], rebuilt)

    def test_a_developer_retry_on_a_moved_base_proposes_the_tip_as_its_rebase_target(
        self,
    ) -> None:
        batch_id = cast(str, self._create_batch()["batch_id"])
        self._accepted_architect(batch_id)
        self._reported_developer(batch_id)
        pinned = self._batch_record(batch_id)["integration_base_commit"]
        unmoved = self._packet(reason_category="code")["route_preview"]["retry"]
        upstream = self._push_upstream()

        preview = self._packet(reason_category="code")["route_preview"]["retry"]
        decided = self._decide(batch_id, "retry", reason_category="code")

        self.assertEqual(unmoved["route"], "developer-retry")
        self.assertNotIn("rebase_target_commit", unmoved)
        routing = self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="code",
            candidate=None,
            route="rebase-fix-forward",
        )
        recorded = dict(routing)
        recorded.pop("decided_at")
        self.assertEqual(recorded, preview)
        self.assertEqual(
            (
                routing["rebase_target_commit"],
                routing["integration_base_commit"],
                routing["retry_item_ids"],
            ),
            (upstream, pinned, []),
        )
        self.assertIn(
            f"rebase-fix-forward: origin/master moved from {pinned} to {upstream}",
            routing["rationale"],
        )
        # The decision only proposes the target: the batch base stays pinned until an accept.
        self.assertEqual(decided["integration_base_commit"], pinned)
        self.assertEqual(decisions._developer_retry_count(decided), 1)
        self.assertEqual(
            self._decision_audits(batch_id)[-1]["route"], "rebase-fix-forward"
        )

    def test_a_developer_tooling_retry_on_a_moved_base_proposes_no_rebase_target(
        self,
    ) -> None:
        batch_id = cast(str, self._create_batch()["batch_id"])
        self._accepted_architect(batch_id)
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit("x")
        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                candidate,
                changed,
                outcome="blocked",
                blockers={
                    "status": "present",
                    "details": "a hook blocked a legitimate check command",
                },
                checks_run=self._checks(brief, "not_run"),
                tooling_blocker=dict(TOOLING_BLOCKER),
            ),
        )
        self._push_upstream()

        decided = self._decide(batch_id, "retry")
        restart = self._dispatch(batch_id, "developer")["brief"]

        routing = self._routing(decided)
        self.assertEqual(routing["route"], "tooling-retry")
        self.assertNotIn("rebase_target_commit", routing)
        self.assertIsNone(restart["rebase_target_commit"])

    def test_a_retry_that_cannot_fetch_the_integration_ref_is_refused_with_a_remedy(
        self,
    ) -> None:
        batch_id = cast(str, self._create_batch()["batch_id"])
        self._accepted_architect(batch_id)
        self._reported_developer(batch_id)
        _git(self.repo, "remote", "set-url", "origin", str(self.tmp / "missing.git"))

        preview = self._packet(reason_category="code")["route_preview"]["retry"]
        with self.assertRaises(coordinator.CoordinatorError) as raised:
            self._decide(batch_id, "retry", reason_category="code")

        self.assertIsNone(preview["route"])
        self.assertIn("must know whether origin/master moved", preview["refused"])
        self.assertEqual(preview["refused"], raised.exception.message)
        self.assertIn("restore access to origin/master", raised.exception.remedy)
        self.assertNotIn("decision", self._batch_record(batch_id)["dispatches"][-1])

    def test_a_brief_whose_rebase_target_left_its_transition_is_refused(self) -> None:
        batch_id, _, _, upstream = self._moved_base_retry()
        retry = self._dispatch(batch_id, "developer")["brief"]
        root = ledger_ops._state_root(self._args(), self.repo)
        stored = ledger_ops._load_dispatch(root, retry["dispatch_id"])

        def rebound(record: JsonObject, transition: JsonObject) -> JsonObject:
            digest = operational_guards.transition_digest(transition)
            return {
                **record,
                "transition": transition,
                "transition_digest": digest,
                "coordinator_approval": {
                    **record["coordinator_approval"],
                    "transition_digest": digest,
                },
            }

        def validate(record: JsonObject) -> None:
            current = ledger_ops._load_batch(root, batch_id)
            current["dispatches"][-1]["brief_sha256"] = hashlib.sha256(
                utils._canonical(record).encode("utf-8")
            ).hexdigest()
            coordinator._validate_dispatch(
                self.repo, coordinator._config(self.repo), root, current, record
            )

        legacy = rebound(
            {k: v for k, v in stored.items() if k != "rebase_target_commit"},
            {k: v for k, v in stored["transition"].items() if k != "rebase_target_sha"},
        )
        validate(legacy)
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "does not match its rebase target"
        ):
            validate({**stored, "rebase_target_commit": None})
        initial = {**stored["transition"], "next_action": "developer"}
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "rebase_target_commit must be null"
        ):
            validate(rebound(stored, initial))
        self.assertEqual(stored["rebase_target_commit"], upstream)

    def test_issue_443_a_moved_base_is_rebased_and_fixed_in_one_developer_retry(
        self,
    ) -> None:
        """Regression for #443 (issue #504): origin/master moved while the batch ran. One
        developer-retry rebases the candidate onto the approved tip and fixes on top of it; its
        accept pins the tip, so code-review starts without a separate stale-base rebase."""
        batch_id, candidate, pinned, upstream = self._moved_base_retry()
        originals = _git(
            self.worktree, "rev-list", "--reverse", f"{pinned}..{candidate}"
        ).splitlines()
        retry = self._dispatch(batch_id, "developer")["brief"]
        self._start(retry["dispatch_id"])
        plan = retry["commit_plan"]
        with self.assertRaisesRegex(
            coordinator.CoordinatorError,
            f"rebase candidate does not contain the integration tip {upstream}",
        ):
            self._submit(
                retry["dispatch_id"],
                self._developer_report(retry, candidate, ["services/b.py"]),
            )
        copies = self._rebase_onto(candidate, upstream)
        fix, _ = self._developer_commit("fix")
        changed = git_utils._changed_files_between(self.repo, upstream, fix)
        rebased = self._rebased_map(originals, copies)
        fixed = self._commit_map([(fix, plan[1])])

        with self.assertRaises(coordinator.CoordinatorError) as missing:
            self._submit(
                retry["dispatch_id"],
                self._developer_report(
                    retry, fix, changed, commit_map=[rebased[0], *fixed]
                ),
            )
        submitted = self._submit(
            retry["dispatch_id"],
            self._developer_report(retry, fix, changed, commit_map=[*rebased, *fixed]),
        )
        packet = self._packet()
        accepted = self._decide(batch_id, "accept")
        self._assess(batch_id, fix, changed)
        review = self._dispatch(batch_id, "code-review", candidate=fix)["brief"]

        self.assertIn(
            f"does not account for previous-candidate commits ['{originals[1]}']",
            missing.exception.message,
        )
        self.assertIn("dropped", missing.exception.remedy)
        check = submitted["rebase_check"]
        self.assertEqual(
            (
                check["rebase_target_commit"],
                check["previous_base_commit"],
                [pair["patch_id_match"] for pair in check["rebased"]],
                check["dropped"],
                check["patch_id_mismatches"],
            ),
            (upstream, pinned, [True, True], [], []),
        )
        self.assertEqual(packet["rebase_check"], check)
        self.assertEqual(accepted["coordinator_decisions"][-1]["rebase_check"], check)
        self.assertEqual(accepted["integration_base_commit"], upstream)
        self.assertEqual(review["candidate_commit"], fix)
        self.assertEqual(decisions._developer_retry_count(accepted), 1)
        self.assertEqual(
            [
                commit_plan.is_developer_retry(brief)
                for brief in self._developer_briefs(batch_id)
            ],
            [False, True],
        )

    def test_a_rebased_copy_changed_by_a_conflict_is_flagged_by_patch_id_only(
        self,
    ) -> None:
        batch_id = cast(str, self._plan_batch(["one", "two"])["batch_id"])
        self._accepted_architect(batch_id)
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        originals, changed = self._commits("a", "b")
        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                originals[-1],
                changed,
                commit_map=self._commit_map(list(zip(originals, brief["commit_plan"]))),
            ),
        )
        (self.repo / "services").mkdir(exist_ok=True)
        (self.repo / "services" / "b.py").write_text(
            "VALUE = 'upstream'\n", encoding="utf-8"
        )
        upstream = self._push_upstream()
        self._decide(batch_id, "retry", reason_category="code")
        retry = self._dispatch(batch_id, "developer")["brief"]
        self._start(retry["dispatch_id"])
        # services/b.py now exists on both sides: the rebase of the second commit conflicts.
        with self.assertRaisesRegex(RuntimeError, f"git rebase {upstream} failed"):
            _git(self.worktree, "rebase", upstream)
        (self.worktree / "services" / "b.py").write_text(
            "VALUE = 'b'\nUPSTREAM = 'upstream'\n", encoding="utf-8"
        )
        _git(self.worktree, "add", "services/b.py")
        _git(self.worktree, "-c", "core.editor=true", "rebase", "--continue")
        copies = _git(
            self.worktree, "rev-list", "--reverse", f"{upstream}..HEAD"
        ).splitlines()

        submitted = self._submit(
            retry["dispatch_id"],
            self._developer_report(
                retry,
                copies[-1],
                git_utils._changed_files_between(self.repo, upstream, copies[-1]),
                commit_map=self._rebased_map(originals, copies),
            ),
        )
        packet = self._packet()
        accepted = self._decide(batch_id, "accept")

        mismatch = [{"rebased_from": originals[1], "commit_sha": copies[1]}]
        self.assertEqual(submitted["state"], "reported")
        self.assertEqual(
            [pair["patch_id_match"] for pair in submitted["rebase_check"]["rebased"]],
            [True, False],
        )
        self.assertEqual(submitted["rebase_check"]["patch_id_mismatches"], mismatch)
        self.assertEqual(packet["rebase_check"]["patch_id_mismatches"], mismatch)
        decision = accepted["coordinator_decisions"][-1]
        self.assertEqual(decision["decision"], "accept")
        self.assertEqual(decision["rebase_check"]["patch_id_mismatches"], mismatch)
        self.assertEqual(accepted["integration_base_commit"], upstream)

    def test_a_retry_of_a_rebased_report_is_measured_from_its_approved_target(
        self,
    ) -> None:
        self._patch_config(retry_policy={"max_developer_retries": 2})
        batch_id, candidate, pinned, upstream = self._moved_base_retry()
        originals = _git(
            self.worktree, "rev-list", "--reverse", f"{pinned}..{candidate}"
        ).splitlines()
        first = self._dispatch(batch_id, "developer")["brief"]
        self._start(first["dispatch_id"])
        copies = self._rebase_onto(candidate, upstream)
        self._submit(
            first["dispatch_id"],
            self._developer_report(
                first,
                copies[-1],
                git_utils._changed_files_between(self.repo, upstream, copies[-1]),
                commit_map=self._rebased_map(originals, copies),
            ),
        )
        decided = self._decide(batch_id, "retry", reason_category="code")
        second = self._dispatch(batch_id, "developer")["brief"]
        self._start(second["dispatch_id"])
        fix, _ = self._developer_commit("fix")
        commit_map = self._commit_map([(fix, second["commit_plan"][0])])

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "changed_files must exactly match commit_sha"
        ):
            self._submit(
                second["dispatch_id"],
                self._developer_report(
                    second,
                    fix,
                    git_utils._changed_files_between(self.repo, pinned, fix),
                    commit_map=commit_map,
                ),
            )
        submitted = self._submit(
            second["dispatch_id"],
            self._developer_report(
                second,
                fix,
                git_utils._changed_files_between(self.repo, upstream, fix),
                commit_map=commit_map,
            ),
        )
        accepted = self._decide(batch_id, "accept")

        self.assertEqual(self._routing(decided)["route"], "developer-retry")
        self.assertEqual(
            (second["rebase_target_commit"], second["snapshot_commit"]),
            (None, copies[-1]),
        )
        self.assertNotIn("rebase_check", submitted)
        self.assertEqual(accepted["integration_base_commit"], upstream)

    def test_another_role_report_never_carries_rebase_check(self) -> None:
        batch_id = cast(str, self._create_batch()["batch_id"])
        self._accepted_architect(batch_id)
        brief = self._dispatch(batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit("x")

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._submit(
                brief["dispatch_id"],
                self._developer_report(
                    brief, candidate, changed, rebase_check={"rebased": []}
                ),
            )

        self.assertIn("only a rebaser report", refused.exception.message)

    def test_a_blocked_rebaser_routes_to_a_developer_retry_and_never_to_qa(
        self,
    ) -> None:
        candidate = self._reviewed_candidate()
        self._push_conflicting_upstream()
        self._decide(self.batch_id, "accept")
        brief = self._dispatch(self.batch_id, "rebaser")["brief"]
        self._start(brief["dispatch_id"])
        self._submit(
            brief["dispatch_id"],
            self._base_report(
                brief,
                "rebaser",
                outcome="blocked",
                commit_sha=candidate,
                changed_files=[],
                checks_run=self._checks(brief, "not_run"),
                blockers={
                    "status": "present",
                    "details": "services/x.py: both sides define the module value",
                },
            ),
        )

        preview = self._packet(reason_category="requirements")["route_preview"]["retry"]
        decided = self._decide(self.batch_id, "retry", reason_category="requirements")

        self.assertEqual(preview["route"], "rebase-fix-forward")
        self.assertEqual(
            (decided["next_action"], self._routing(decided)["next_role"]),
            ("developer-retry", "developer"),
        )
        with self.assertRaises(coordinator.CoordinatorError):
            self._dispatch(self.batch_id, "qa", candidate=candidate)

    def test_a_retry_of_a_rebaser_blocked_after_its_rebase_continues_the_rebased_head(
        self,
    ) -> None:
        upstream, head, decided, retry = self._retried_rebaser_head()

        self.assertEqual(decided["next_action"], "developer-retry")
        self.assertNotEqual(self._routing(decided)["route"], "rebase-fix-forward")
        self.assertEqual(retry["snapshot_commit"], head)
        self.assertIsNone(retry["rebase_target_commit"])

        candidate, _ = self._developer_commit("fix")
        changed = git_utils._changed_files_between(self.repo, upstream, candidate)
        self._submit(
            retry["dispatch_id"], self._developer_report(retry, candidate, changed)
        )
        accepted = self._decide(self.batch_id, "accept")

        self.assertEqual(accepted["next_action"], "risk-assessment")
        self.assertEqual(accepted["integration_base_commit"], upstream)

    def test_a_transport_failure_of_the_rebaser_repeats_the_same_rebase(self) -> None:
        candidate = self._reviewed_candidate()
        upstream = self._push_upstream()
        self._decide(self.batch_id, "accept")
        brief = self._dispatch(self.batch_id, "rebaser")["brief"]
        self._start(brief["dispatch_id"])
        self._submit(
            brief["dispatch_id"],
            self._base_report(
                brief,
                "rebaser",
                outcome="blocked",
                commit_sha=candidate,
                changed_files=[],
                checks_run=self._checks(brief, "not_run"),
                blockers={"status": "present", "details": "the session was lost"},
            ),
        )
        upstream_again = self._push_upstream("later")

        decided = self._decide(self.batch_id, "retry", reason_category="transport")
        again = self._dispatch(self.batch_id, "rebaser")["brief"]

        routing = self._routing(decided)
        self.assertEqual(
            (routing["route"], routing["next_action"], routing["next_role"]),
            ("same-candidate-rerun", "rebase", "rebaser"),
        )
        self.assertNotEqual(upstream, upstream_again)
        self.assertEqual(
            (again["snapshot_commit"], again["rebase_target_commit"]),
            (candidate, upstream),
        )
        self.assertEqual(decisions._developer_retry_count(decided), 0)

    def test_a_merge_of_the_target_mapped_as_its_own_rebased_copy_is_refused(
        self,
    ) -> None:
        """Issue #625: a rebase-fix-forward that merges the target instead of rebasing keeps the
        reviewed commit after the target. Mapped as its own rebased copy, it would count as
        reviewed by patch-id and loop the delta-review's origin walk inside the ledger lock, so
        report submit refuses it with the rebase as the remedy."""
        batch_id = cast(str, self._plan_batch(["add simple marker"])["batch_id"])
        self._accepted_architect(batch_id)
        _, candidate, changed = self._reported_developer(batch_id)
        self._decide(batch_id, "accept")
        self._assess_without_triggers(batch_id, candidate, changed)
        self._reported_review(
            batch_id, candidate, spec=("warning", [dict(self.SPEC_WARNING)])
        )
        upstream = self._push_upstream()
        self.assertEqual(
            self._routing(self._decide(batch_id, "retry"))["route"],
            "rebase-fix-forward",
        )
        retry = self._dispatch(batch_id, "developer")["brief"]
        self._start(retry["dispatch_id"])
        _git(self.worktree, "merge", "--no-ff", "--no-edit", upstream)
        merge = _git(self.worktree, "rev-parse", "HEAD")

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            self._submit(
                retry["dispatch_id"],
                self._developer_report(
                    retry,
                    merge,
                    git_utils._changed_files_between(self.repo, upstream, merge),
                    commit_map=[
                        *self._rebased_map([candidate], [candidate]),
                        *self._commit_map([(merge, retry["commit_plan"][0])]),
                    ],
                ),
            )

        self.assertIn(
            f"rebased copies of themselves: ['{candidate}']", refused.exception.message
        )
        self.assertIn("git rebase --onto", refused.exception.remedy)
        self.assertNotIn("report", self._entry(retry["dispatch_id"]))
