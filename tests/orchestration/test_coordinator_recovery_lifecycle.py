"""Coordinator recovery, pause/resume, checkpoint, supersede, liveness, and attention tests."""

from __future__ import annotations
import json
import uuid
from typing import cast
from unittest import mock
from harness.orchestration import (
    coordinator,
    extensions,
    qa_lane,
)
from harness.orchestration.core import git_utils, workspace
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.ledger import (
    BatchRecord,
    DispatchStatusRecord,
    LifecycleLedger,
    ledger_ops,
)
from harness.orchestration.workflow import (
    decisions,
    dispatch,
    history,
)
from .legacy_state import file_ledger_source

from tests.orchestration._coordinator_harness import (
    TOOLING_BLOCKER,
    CoordinatorRetryRoutingBase,
    _git,
)


class CoordinatorRecoveryLifecycleTests(CoordinatorRetryRoutingBase):
    def test_resume_failed_developer_start_keeps_accepted_architect(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        failed = self._dispatch(batch["batch_id"], "developer")["brief"]
        coordinator.send_dispatch(
            self._args(
                dispatch=failed["dispatch_id"],
                adapter=None,
                adapter_arg=None,
                checkout=None,
            )
        )
        with self.assertRaises(coordinator.CoordinatorError):
            coordinator.self_report_dispatch(
                self._args(
                    dispatch=failed["dispatch_id"],
                    model="wrong-model",
                    worktree=None,
                )
            )

        resumed = coordinator.resume_batch(
            self._args(batch=batch["batch_id"], reason="startup mismatch fixed")
        )
        retry = self._dispatch(batch["batch_id"], "developer")["brief"]

        self.assertEqual(resumed["next_action"], "developer")
        self.assertNotEqual(retry["dispatch_id"], failed["dispatch_id"])
        stored = self._batch_record(batch["batch_id"])
        self.assertEqual(stored["dispatches"][0]["decision"]["decision"], "accept")
        self.assertEqual(
            [entry["role"] for entry in stored["dispatches"]],
            ["architect", "developer", "developer"],
        )

    def test_resume_stale_developer_dispatch_keeps_architect(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        stalled = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(stalled["dispatch_id"])
        self._age_heartbeat(stalled["dispatch_id"], 7200)
        event = coordinator.wait_dispatch(
            self._args(
                dispatch=stalled["dispatch_id"],
                timeout=1,
                poll_interval=1,
                stale_after=900,
            )
        )
        self.assertEqual(event["event"], "stale")

        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "timeout is not proof"
        ):
            coordinator.resume_batch(
                self._args(batch=batch["batch_id"], reason="worker timed out")
            )
        resumed = coordinator.resume_batch(
            self._args(
                batch=batch["batch_id"],
                reason="runtime stopped after timeout",
                runtime_stopped=True,
                **self._approval(),
            )
        )
        retry = self._dispatch(batch["batch_id"], "developer")["brief"]

        self.assertEqual(resumed["next_action"], "developer")
        self.assertNotEqual(retry["dispatch_id"], stalled["dispatch_id"])
        self.assertFalse(self._batch_record(batch["batch_id"]).get("needs_attention"))

    def test_a_tooling_blocked_developer_restarts_from_its_last_commit(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(developer["dispatch_id"])
        candidate, changed = self._developer_commit("tooled")
        self._submit(
            developer["dispatch_id"],
            self._developer_report(
                developer,
                candidate,
                changed,
                outcome="blocked",
                blockers={
                    "status": "present",
                    "details": "a hook blocked a legitimate check command",
                },
                checks_run=self._checks(developer, "not_run"),
                tooling_blocker=dict(TOOLING_BLOCKER),
            ),
        )

        decided = self._decide(batch["batch_id"], "retry")

        self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="tooling",
            candidate=candidate,
            route="tooling-retry",
        )
        self.assertNotIn("candidate_registrations", decided)
        retry = self._dispatch(batch["batch_id"], "developer")["brief"]
        self.assertNotEqual(retry["dispatch_id"], developer["dispatch_id"])
        self.assertEqual(retry["snapshot_commit"], candidate)
        self.assertEqual(retry["transition"]["reason_category"], "tooling")
        self.assertEqual(retry["transition"]["next_action"], "developer-retry")

    def test_a_blocked_commit_lists_its_uncommitted_files_for_the_restart(
        self,
    ) -> None:
        # Issue #502: a hook blocked the developer's git commit; nothing is reverted, the report
        # lists the uncommitted files and the restart inherits exactly them.
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        developer = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(developer["dispatch_id"])
        candidate, changed = self._developer_commit("tooled")
        (self.worktree / "services" / "wip.py").write_text(
            "WIP = 1\n", encoding="utf-8"
        )
        blocker = {
            **TOOLING_BLOCKER,
            "command": "git commit -m 'feat: wip'",
            "uncommitted_files": ["services/wip.py"],
        }

        def report(tooling_blocker: object) -> JsonObject:
            return self._developer_report(
                developer,
                candidate,
                changed,
                outcome="blocked",
                blockers={"status": "present", "details": "a hook blocked git commit"},
                checks_run=self._checks(developer, "not_run"),
                tooling_blocker=tooling_blocker,
            )

        for invalid in (
            "services/wip.py",
            [],
            ["services/wip.py", "services/wip.py"],
            [" "],
            [7],
            ["/services/wip.py"],
            ["services/../wip.py"],
            ["./services/wip.py"],
            ["services//wip.py"],
            ["services\\wip.py"],
        ):
            with self.subTest(uncommitted_files=invalid):
                with self.assertRaisesRegex(
                    coordinator.CoordinatorError, "uncommitted_files"
                ):
                    self._submit(
                        developer["dispatch_id"],
                        report({**blocker, "uncommitted_files": invalid}),
                    )
        submitted = self._submit(developer["dispatch_id"], report(blocker))
        markdown = (
            self._stored(submitted["report"])
            .with_suffix(".md")
            .read_text(encoding="utf-8")
        )
        self.assertIn("Uncommitted files: services/wip.py", markdown)
        decided = self._decide(batch["batch_id"], "retry")
        self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="tooling",
            candidate=candidate,
            route="tooling-retry",
        )

        start = self._developer_preflight(batch["batch_id"])["retry_start"]

        self.assertEqual(
            start["handoff"]["developer_report"]["tooling_blocker"],
            blocker,
        )
        (self.worktree / "services" / "extra.py").write_text(
            "X = 1\n", encoding="utf-8"
        )
        with self.assertRaisesRegex(
            coordinator.CoordinatorError,
            "not listed in the blocked report: services/extra.py",
        ):
            self._developer_preflight(batch["batch_id"])

    def test_developer_retry_preflight_starts_from_a_checkpoint_shaped_handoff(
        self,
    ) -> None:
        # Issue #524: the retry starts from the developer report, the retry decision with its
        # findings, the commit plan and the Context Package ID -- not the earlier session's history.
        batch_id = self._create_batch()["batch_id"]
        self._accepted_architect(batch_id)
        candidate = self._accepted_candidate(batch_id)
        developer = self._batch_record(batch_id)["dispatches"][-1]
        blocker = {"severity": "blocker", "summary": "wrong", "evidence": "a.py:1"}
        review = self._reported_review(
            batch_id,
            candidate,
            outcome="blocked",
            blockers={"status": "present", "details": "fix needed"},
            spec=("blocker", [blocker]),
        )
        self._decide(batch_id, "retry")

        start = self._developer_preflight(batch_id)["retry_start"]

        handoff = start["handoff"]
        self.assertEqual(
            (
                handoff["developer_report"]["dispatch_id"],
                handoff["developer_report"]["commit_sha"],
            ),
            (developer["dispatch_id"], candidate),
        )
        self.assertEqual(
            handoff["commit_plan"],
            coordinator._read_object(
                self._records() / "dispatches" / f"{developer['dispatch_id']}.json",
                "dispatch",
            )["commit_plan"],
        )
        self.assertEqual(
            handoff["context_package_id"],
            self._batch_record(batch_id)["context_packages"][-1]["context_package_id"],
        )
        decision = handoff["retry_decision"]
        self.assertEqual(
            (decision["dispatch_id"], decision["route"]),
            (review["dispatch_id"], "fix-forward"),
        )
        self.assertEqual(decision["findings"], [{"axis": "spec", **blocker}])
        self.assertFalse(start["context_estimate"]["compacted"])
        self.assertIsNone(start["warning"])

    # -- abandon -------------------------------------------------------------------------------

    def test_abandon_requires_explicit_approval_and_a_reason(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._infra_review(batch["batch_id"], candidate)

        for label, extra in (
            ("no reason", {}),
            ("blank reason", {"reason": "   "}),
            ("no approver", {"reason": "superseded", "approved_by": ""}),
            ("no approval time", {"reason": "superseded", "approved_at": None}),
        ):
            with self.subTest(label):
                with self.assertRaises(coordinator.CoordinatorError):
                    self._decide(batch["batch_id"], "abandon", **extra)
                self.assertEqual(
                    self._batch_record(batch["batch_id"])["state"], "awaiting-approval"
                )

    def test_abandon_is_terminal_keeps_all_evidence_and_allows_a_fresh_batch(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        review = self._infra_review(batch["batch_id"], candidate)
        immutable_before = {
            path: path.read_bytes()
            for path in self._records().rglob("*")
            if path.is_file() and path.parent.name not in {"audit", "batches"}
        }
        staged = workspace._agent_inbox(self.repo) / f"{review['dispatch_id']}.json"
        self.assertTrue(staged.is_file())

        decided = self._decide(
            batch["batch_id"], "abandon", reason="superseded by a fresh plan"
        )

        self.assertEqual(decided["state"], "abandoned")
        self.assertNotIn("next_action", decided)
        self.assertNotIn("required_next_role", decided)
        entry = decided["coordinator_decisions"][-1]
        self.assertEqual(
            (entry["decision"], entry["note"]),
            ("abandon", "superseded by a fresh plan"),
        )
        self.assertEqual(entry["approved_by"], "Malove")
        routing = entry["routing"]
        self.assertEqual(
            {key: value for key, value in routing.items() if key != "rationale"},
            {
                "route": "abandon",
                "previous_role": "code-review",
                "reason_category": None,
                "next_role": None,
                "next_action": None,
                "candidate_commit": None,
                "decided_at": routing["decided_at"],
            },
        )
        self.assertTrue(routing["decided_at"])
        self.assertNotIn("superseded", routing["rationale"])
        self.assertEqual(decided["dispatches"][-1]["decision"]["routing"], routing)
        self.assertEqual(decided["abandoned"]["reason"], "superseded by a fresh plan")
        self.assertEqual(
            decided["abandoned"]["last_accepted"]["candidate_commit"], candidate
        )
        for path, content in immutable_before.items():
            self.assertEqual(path.read_bytes(), content, path.name)
        self.assertTrue(self.worktree.is_dir())
        self.assertEqual(_git(self.worktree, "rev-parse", "HEAD"), candidate)
        self.assertTrue(
            (self._records() / "reports" / f"{review['dispatch_id']}.json").is_file()
        )
        self.assertFalse(
            staged.exists(),
            "the staged copy is cleaned up; the immutable report is evidence and stays",
        )
        with self.assertRaises(coordinator.CoordinatorError):
            self._dispatch(batch["batch_id"], "code-review", candidate=candidate)
        self.assertEqual(
            coordinator.list_batches(self._args(ticket="#244", state=None, open=True))[
                "batches"
            ],
            [],
        )
        fresh = coordinator.create_batch(self._args(**self._batch_plan()))
        self.assertNotEqual(fresh["batch_id"], batch["batch_id"])
        self.assertEqual(fresh["state"], "planned")

    def test_batch_create_supersedes_requires_a_human_approval_and_writes_nothing(
        self,
    ) -> None:
        source, _ = self._abandoned_batch()
        before = self._ledger_bytes()
        for label, plan, message in (
            (
                "no approval",
                self._superseding_plan(source, approved_by=None, approved_at=None),
                "requires a human approval",
            ),
            (
                "half an approval",
                self._superseding_plan(source, approved_at=None),
                "requires a human approval",
            ),
            (
                "a policy approver",
                self._superseding_plan(source, approved_by="policy:auto"),
                "never by a policy",
            ),
            (
                "approval flags without --supersedes",
                self._superseding_plan(None),
                "approve only --supersedes",
            ),
        ):
            with self.subTest(label):
                with self.assertRaises(coordinator.CoordinatorError) as refused:
                    coordinator.create_batch(self._args(**plan))
                self.assertIn(message, refused.exception.message)
                self.assertTrue(refused.exception.remedy)
                self.assertEqual(self._ledger_bytes(), before)

    def test_batch_create_supersedes_refuses_a_source_it_cannot_resume(self) -> None:
        failed = cast(str, self._create_batch()["batch_id"])
        coordinator.abandon_batch(
            self._args(batch=failed, reason="worker died", **self._approval())
        )
        unaccepted = cast(
            str, coordinator.create_batch(self._args(**self._batch_plan()))["batch_id"]
        )
        coordinator.approve_batch(self._args(batch=unaccepted, **self._approval()))
        self._reported_architect(unaccepted)
        self._decide(unaccepted, "abandon", reason="architect dead end")
        source = cast(
            str, coordinator.create_batch(self._args(**self._batch_plan()))["batch_id"]
        )
        coordinator.approve_batch(self._args(batch=source, **self._approval()))
        self.batch_id = source
        self._accepted_architect(source)
        self._decide_abandon_after_candidate(source)
        before = self._ledger_bytes()
        for label, plan, message, remedy in (
            (
                "a batch abandoned before any accept",
                self._superseding_plan(failed),
                "no abandoned.last_accepted record",
                "ordinary batch",
            ),
            (
                "nothing accepted",
                self._superseding_plan(unaccepted),
                "no abandoned.last_accepted record",
                "ordinary batch",
            ),
            (
                "another ticket",
                self._superseding_plan(source, ticket="#245"),
                "belongs to ticket '#244'",
                "--ticket #244",
            ),
            (
                "another issue branch",
                self._superseding_plan(source, branch="feature/issue-244-other"),
                f"belongs to branch {self.branch!r}",
                f"--branch {self.branch}",
            ),
            (
                "a missing batch",
                self._superseding_plan(f"batch-{uuid.uuid4()}"),
                "does not exist",
                "batch list",
            ),
        ):
            with self.subTest(label):
                with self.assertRaises(coordinator.CoordinatorError) as refused:
                    coordinator.create_batch(self._args(**plan))
                self.assertIn(message, refused.exception.message)
                self.assertIn(remedy, refused.exception.remedy)
                self.assertEqual(self._ledger_bytes(), before)

    def test_a_superseding_source_without_an_accept_names_the_batch_it_superseded(
        self,
    ) -> None:
        first, candidate = self._abandoned_batch()
        second = cast(str, self._supersede(first)["batch_id"])
        coordinator.approve_batch(self._args(batch=second, **self._approval()))
        self._abandon_after_a_blocked_developer(second)
        self.assertIsNone(self._batch_record(second)["abandoned"]["last_accepted"])
        before = self._ledger_bytes()

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            coordinator.create_batch(self._args(**self._superseding_plan(second)))

        self.assertIn("no abandoned.last_accepted record", refused.exception.message)
        self.assertIn(f"--supersedes {first}", refused.exception.remedy)
        self.assertIn("ordinary batch", refused.exception.remedy)
        self.assertEqual(self._ledger_bytes(), before)
        again = self._supersede(first)
        self.assertEqual(
            (again["supersedes"]["batch_id"], again["supersedes"]["start_commit"]),
            (first, candidate),
        )

    def test_a_superseding_batch_links_its_abandoned_batch_and_records_the_route(
        self,
    ) -> None:
        source, candidate = self._abandoned_batch()
        source_bytes = (self._records() / "batches" / f"{source}.json").read_bytes()
        abandoned = self._batch_record(source)["abandoned"]

        batch = self._supersede(source)

        link = batch["supersedes"]
        self.assertEqual(
            (
                link["batch_id"],
                link["approved_by"],
                link["approved_at"],
                link["last_accepted"],
                link["definition_of_done_matches"],
            ),
            (
                source,
                "Malove",
                self.APPROVED_AT,
                abandoned["last_accepted"],
                True,
            ),
        )
        self.assertEqual(abandoned["last_accepted"]["candidate_commit"], candidate)
        plan = coordinator._read_object(
            self._records() / "plans" / f"{batch['batch_id']}.json", "plan"
        )
        self.assertEqual(plan["supersedes"], link)
        (decision,) = batch["coordinator_decisions"]
        self.assertEqual(
            (
                decision["decision"],
                decision["approved_by"],
                decision["routing"]["route"],
            ),
            ("supersede", "Malove", "supersede"),
        )
        self.assertEqual(decision["routing"]["superseded_batch_id"], source)
        (audit,) = self._decision_audits(batch["batch_id"])
        self.assertEqual(
            (audit["decision"], audit["route"], audit["approver"]),
            ("supersede", "supersede", {"kind": "human", "name": "Malove"}),
        )
        self.assertEqual(audit["evidence"]["batch_id"], source)
        self.assertEqual(audit["evidence"]["last_accepted"], abandoned["last_accepted"])
        stored = self._batch_record(batch["batch_id"])
        self.assertEqual(
            (stored["supersedes"], stored["coordinator_decisions"]),
            (link, batch["coordinator_decisions"]),
        )
        self.assertEqual(
            (stored["state"], stored["dispatches"], stored["risk_assessments"]),
            ("planned", [], []),
        )
        for field in ("carried_items", "candidate_registrations", "abandoned"):
            self.assertNotIn(field, stored)
        self.assertEqual(
            (self._records() / "batches" / f"{source}.json").read_bytes(), source_bytes
        )
        root = ledger_ops._state_root(self._args(), self.repo)
        tampered = {**stored, "supersedes": {**link, "batch_id": "batch-other"}}
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "supersedes link does not match"
        ):
            history._validate_batch_integrity(root, tampered)
        approved = coordinator.approve_batch(
            self._args(batch=batch["batch_id"], **self._approval())
        )
        self.assertEqual(approved["supersedes"], link)

    def test_a_source_with_an_accepted_stage_resumes_only_by_the_ordinary_supersede(
        self,
    ) -> None:
        source, _ = self._abandoned_batch()
        architect = next(
            item
            for item in self._batch_record(source)["dispatches"]
            if item["role"] == "architect"
        )
        before = self._ledger_bytes()

        with self.assertRaises(coordinator.CoordinatorError) as refused:
            coordinator.create_batch(
                self._args(
                    **self._superseding_plan(
                        source, **self._architect_confirmation(architect)
                    )
                )
            )

        self.assertIn("abandoned.last_accepted", refused.exception.message)
        self.assertIn("drop --carry-architect", refused.exception.remedy)
        self.assertEqual(self._ledger_bytes(), before)

    def test_a_superseding_batch_superseded_again_keeps_the_first_architect(
        self,
    ) -> None:
        first, candidate, entries = self._abandoned_with_pinned_plan()
        reference = self._supersede(first)["supersedes"]["architect"]
        second = self.batch_id
        coordinator.approve_batch(self._args(batch=second, **self._approval()))
        brief = self._dispatch(second, "developer")["brief"]
        self._start(brief["dispatch_id"])
        fix, changed = self._developer_commit("second")
        self._submit(
            brief["dispatch_id"],
            self._superseding_initial_report(brief, candidate, fix, changed),
        )
        self._decide(second, "accept")
        self._assess(second, fix, changed)
        self._infra_review(second, fix)
        self._decide(second, "abandon", reason="review dead end again")

        third = self._supersede(second)

        self.assertEqual(third["supersedes"]["architect"], reference)
        self.assertEqual(reference["batch_id"], first)
        self.assertEqual(
            (third["supersedes"]["start_commit"], third["commit_plan"]),
            (fix, entries),
        )
        self.assertEqual(third["next_action"], "developer")

    def test_issue_443_an_abandoned_dead_end_resumes_in_a_superseding_batch(
        self,
    ) -> None:
        """Regression for #443 (issue #506): a review dead end forced an abandon, and the work
        restarted with a new architect and commits cherry-picked by hand. A superseding batch
        resumes from abandoned.last_accepted: no architect dispatch, no cherry-pick, and risk
        assessment, code-review and QA run again on the new candidate."""
        blocker = {
            "severity": "blocker",
            "summary": "data loss",
            "evidence": "services/x.py:1",
        }
        source = cast(str, self._create_batch()["batch_id"])
        self._reported_architect(source)
        entries = [self._plan_entry("route-retries", [1])]
        self._decide(source, "accept", commit_plan_file=self._plan_file(entries))
        candidate = self._accepted_candidate(source)
        self._reported_review(source, candidate, standards=("blocker", [blocker]))
        exhausted = {"max_developer_retries": 0}
        with mock.patch.object(decisions, "_retry_policy", return_value=exhausted):
            with self.assertRaisesRegex(
                coordinator.CoordinatorError, "budget is exhausted"
            ):
                self._decide(source, "retry")
            self._decide(source, "abandon", reason="review blocker, no retry left")
        abandoned = self._batch_record(source)
        owned = {
            source,
            *(item["dispatch_id"] for item in abandoned["dispatches"]),
            *(item["risk_assessment_id"] for item in abandoned["risk_assessments"]),
        }
        source_files = {
            path: path.read_bytes()
            for path in self._records().rglob("*")
            if path.is_file() and any(owned_id in path.name for owned_id in owned)
        }
        audit_files = {
            path: path.read_bytes() for path in (self._records() / "audit").glob("*")
        }

        batch_id = cast(str, self._supersede(source)["batch_id"])
        coordinator.approve_batch(self._args(batch=batch_id, **self._approval()))
        developer = self._dispatch(batch_id, "developer")["brief"]
        self._start(developer["dispatch_id"])
        fix, changed = self._developer_commit("fix")
        self._submit(
            developer["dispatch_id"],
            self._superseding_initial_report(developer, candidate, fix, changed),
        )
        self._decide(batch_id, "accept")
        self._assess(batch_id, fix, changed)
        review = self._reported_review(batch_id, fix)
        self._decide(batch_id, "accept")
        self._reported_qa(batch_id, fix)
        resumed = self._decide(batch_id, "accept")

        self.assertEqual(
            (
                developer["snapshot_commit"],
                developer["worktree"],
                developer["commit_plan"],
            ),
            (candidate, str(self.worktree), entries),
        )
        self.assertEqual(
            [item["role"] for item in resumed["dispatches"]],
            ["developer", "code-review", "qa"],
            "no architect dispatch runs again",
        )
        self.assertEqual(resumed["next_action"], "publish")
        self.assertEqual(
            _git(self.worktree, "rev-list", f"{candidate}..HEAD").split(),
            [fix],
            "the new candidate adds one commit on top of the old one; nothing was cherry-picked",
        )
        self.assertEqual(review["candidate_commit"], fix)
        self.assertEqual(
            [item["candidate_commit"] for item in resumed["risk_assessments"]], [fix]
        )
        self.assertFalse(
            owned & {item["risk_assessment_id"] for item in resumed["risk_assessments"]}
        )
        self.assertEqual(
            [item["decision"] for item in resumed["coordinator_decisions"]],
            ["supersede", "accept", "accept", "accept"],
        )
        for field in ("carried_items", "candidate_registrations", "abandoned"):
            self.assertNotIn(field, resumed)
        self.assertTrue(source_files and audit_files)
        for path, content in {**source_files, **audit_files}.items():
            self.assertEqual(path.read_bytes(), content, path.name)

    def test_an_abandon_decision_audits_the_abandon_route(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        review = self._infra_review(batch["batch_id"], candidate)
        evidence = self._report_evidence(batch["batch_id"], review["dispatch_id"])

        self._decide(batch["batch_id"], "abandon", reason="superseded")

        audit = self._decision_audits(batch["batch_id"])[-1]
        self.assertEqual(
            (audit["decision"], audit["route"], audit["evidence"], audit["approver"]),
            ("abandon", "abandon", evidence, {"kind": "human", "name": "Malove"}),
        )

    @file_ledger_source
    def test_abandon_closes_unreported_dispatches_and_names_them(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        review = self._infra_review(batch["batch_id"], candidate)
        root = ledger_ops._state_root(self._args(), self.repo)
        ledger = LifecycleLedger(root)
        open_id = f"dispatch-{uuid.uuid4()}"
        with ledger_ops._ledger_lock(ledger):
            qa_lane._enqueue(ledger, open_id)
            record = ledger_ops._load_batch(root, batch["batch_id"])
            record["dispatches"].append(
                {
                    "dispatch_id": open_id,
                    "role": "qa",
                    "state": "approved",
                    "brief_sha256": "0" * 64,
                }
            )
            ledger_ops._replace_record(ledger, BatchRecord.from_dict(record))
            ledger_ops._write_record(
                ledger,
                DispatchStatusRecord.from_dict(
                    {
                        "dispatch_id": open_id,
                        "state": "approved",
                        "updated_at": coordinator._now(),
                    },
                ),
            )

        decided = self._decide(batch["batch_id"], "abandon", reason="operator restart")

        states = {item["dispatch_id"]: item["state"] for item in decided["dispatches"]}
        self.assertEqual(states[open_id], "abandoned")
        self.assertEqual(states[review["dispatch_id"]], "reported")
        status = coordinator._read_object(
            self._records() / "dispatch-status" / f"{open_id}.json", "status"
        )
        self.assertEqual(status["state"], "abandoned")
        self.assertEqual(decided["abandoned"]["open_dispatches"], [open_id])
        self.assertEqual(
            list((self._records() / "qa-lane" / "queue").glob("*.json")),
            [],
            "a dead QA queue entry must not hold the lane",
        )

    def test_batch_abandon_records_operator_refusal_and_closes_open_dispatches(
        self,
    ) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]

        result = coordinator.abandon_batch(
            self._args(
                batch=batch["batch_id"],
                reason="worker died before confirming its model",
                **self._approval(),
            )
        )

        self.assertEqual(
            (result["state"], result["abandoned_dispatches"]),
            ("abandoned", [brief["dispatch_id"]]),
        )
        record = self._batch_record(batch["batch_id"])
        self.assertEqual(record["dispatches"][0]["state"], "abandoned")
        self.assertEqual(
            record["abandoned"]["reason"], "worker died before confirming its model"
        )

    def test_batch_abandon_after_startup_failure_preserves_accepted_candidate(
        self,
    ) -> None:
        batch = self._create_batch()
        batch_id = batch["batch_id"]
        self._accepted_architect(batch_id)
        candidate = self._accepted_candidate(batch_id)
        brief = self._dispatch(batch_id, "code-review", candidate=candidate)["brief"]
        coordinator.abandon_batch(
            self._args(
                batch=batch_id,
                reason="operator stops a failed launch",
                **self._approval(),
            )
        )
        source = self._batch_record(batch_id)
        self.assertEqual(source["state"], "abandoned")
        self.assertEqual(
            source["abandoned"]["last_accepted"]["candidate_commit"], candidate
        )
        self.assertIn(brief["dispatch_id"], source["abandoned"]["open_dispatches"])
        resumed = coordinator.create_batch(
            self._args(**self._superseding_plan(batch_id))
        )
        self.assertEqual(resumed["supersedes"]["start_commit"], candidate)
        self.assertEqual(resumed["next_action"], "developer")

    def test_a_decision_blocked_batch_holds_work_until_operator_abandons(self) -> None:
        first = self._create_batch()
        self._accepted_architect(first["batch_id"])
        candidate = self._accepted_candidate(first["batch_id"])
        self._infra_review(first["batch_id"], candidate)
        self._decide(
            first["batch_id"], "block", reason_category="verification-infrastructure"
        )
        self.assertEqual(self._batch_record(first["batch_id"])["state"], "blocked")
        with self.assertRaises(coordinator.CoordinatorError):
            self._second_batch("held-by-block", ticket="#244")
        coordinator.abandon_batch(
            self._args(
                batch=first["batch_id"],
                reason="operator closes blocked attempt",
                **self._approval(),
            )
        )
        retry = self._second_batch("after-block", ticket="#244")
        self.assertNotEqual(retry["batch_id"], first["batch_id"])

    def test_abandon_is_valid_before_any_candidate_exists(self) -> None:
        batch = self._create_batch()
        brief = self._dispatch(batch["batch_id"], "architect")["brief"]
        self._start(brief["dispatch_id"])
        self._submit(brief["dispatch_id"], self._base_report(brief, "architect"))

        decided = self._decide(
            batch["batch_id"], "abandon", reason="requirements withdrawn"
        )

        self.assertEqual(decided["state"], "abandoned")
        self.assertIsNone(decided["abandoned"]["last_accepted"])

    # 1. context pressure

    def test_critical_context_pressure_asks_for_a_checkpoint_but_never_changes_routing(
        self,
    ) -> None:
        batch = self._create_batch()
        brief = self._live_architect(batch["batch_id"])
        before = self._batch_record(batch["batch_id"])
        brief_bytes = (
            self._records() / "dispatches" / f"{brief['dispatch_id']}.json"
        ).read_bytes()

        ok = self._pressure(brief["dispatch_id"], 100_000)
        warning = self._pressure(brief["dispatch_id"], 130_000)
        critical = self._pressure(brief["dispatch_id"], 160_000)

        self.assertEqual(
            [item["level"] for item in (ok, warning, critical)],
            ["ok", "warning", "critical"],
        )
        self.assertEqual(
            {
                key: critical[key]
                for key in (
                    "observed_tokens",
                    "context_limit",
                    "warning_threshold",
                    "level",
                )
            },
            {
                "observed_tokens": 160_000,
                "context_limit": brief["context_budget"],
                "warning_threshold": 120_000,
                "level": "critical",
            },
        )
        self.assertTrue(critical["recorded_at"].strip())
        self.assertTrue(critical["action_required"])
        self.assertFalse(ok["action_required"])
        after = self._batch_record(batch["batch_id"])
        self.assertEqual(len(after["context_pressure"]), 3)
        for field in (
            "state",
            "next_action",
            "required_next_role",
            "coordinator_decisions",
            "dispatches",
            "coordinator_approval",
        ):
            self.assertEqual(after.get(field), before.get(field), field)
        self.assertFalse(after.get("needs_attention", False))
        self.assertEqual(
            (
                self._records() / "dispatches" / f"{brief['dispatch_id']}.json"
            ).read_bytes(),
            brief_bytes,
        )

    def test_committed_checkpoint_continuation_attests_exact_progress_and_completes_plan(
        self,
    ) -> None:
        self._patch_config(worker_attestation_required=True)
        batch = self._create_batch(
            definition_of_done=["first slice", "remaining slice"]
        )
        self._accepted_architect(batch["batch_id"])
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(brief["dispatch_id"])
        brief_path = self._records() / "dispatches" / f"{brief['dispatch_id']}.json"
        original_brief = brief_path.read_bytes()
        first, changed = self._developer_commit("first")
        checkpoint = self._checkpoint_writer(brief, first, changed)
        self._resume_writer(brief, checkpoint)

        attested = coordinator.self_report_dispatch(
            self._args(
                dispatch=brief["dispatch_id"],
                model="sonnet",
                worktree=str(self.worktree),
            )
        )

        self.assertEqual(attested["state"], "working")
        self.assertEqual(brief_path.read_bytes(), original_brief)
        final, changed = self._developer_commit("remaining")
        report = self._developer_report(
            brief,
            final,
            changed,
            commit_map=[
                {"commit_sha": first, "plan_entry_id": brief["commit_plan"][0]["id"]},
                {"commit_sha": final, "plan_entry_id": brief["commit_plan"][1]["id"]},
            ],
        )
        self.assertEqual(
            self._submit(brief["dispatch_id"], report)["state"], "reported"
        )
        self.assertEqual(
            self._decide(batch["batch_id"], "accept")["next_action"], "risk-assessment"
        )

    def test_startup_recovery_preserves_checkpoint_commits_before_first_completion(
        self,
    ) -> None:
        self._patch_config(worker_attestation_required=True)
        batch = self._create_batch(
            definition_of_done=["first slice", "remaining slice"]
        )
        batch_id = batch["batch_id"]
        self._accepted_architect(batch_id)
        original = self._dispatch(batch_id, "developer")["brief"]
        self._start(original["dispatch_id"])
        first, changed = self._developer_commit("first")
        checkpoint = self._checkpoint_writer(original, first, changed)
        self._resume_writer(original, checkpoint)
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "approved brief resolved"
        ):
            coordinator.self_report_dispatch(
                self._args(
                    dispatch=original["dispatch_id"],
                    model="wrong-model",
                    worktree=str(self.worktree),
                )
            )
        coordinator.resume_batch(
            self._args(batch=batch_id, reason="restore approved model")
        )

        replacement = self._dispatch(batch_id, "developer", candidate=first)["brief"]

        self.assertEqual(replacement["snapshot_commit"], first)
        self.assertEqual(replacement["commit_plan"], original["commit_plan"])
        self.assertIsNone(replacement["risk_assessment_id"])
        self.assertEqual(
            self._batch_record(batch_id)["dispatches"][-2]["state"], "abandoned"
        )
        self._start(replacement["dispatch_id"])
        final, changed = self._developer_commit("remaining")
        full_map = [
            {"commit_sha": first, "plan_entry_id": replacement["commit_plan"][0]["id"]},
            {"commit_sha": final, "plan_entry_id": replacement["commit_plan"][1]["id"]},
        ]
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, "each created commit"
        ):
            self._submit(
                replacement["dispatch_id"],
                self._developer_report(
                    replacement, final, changed, commit_map=full_map[1:]
                ),
            )
        self.assertEqual(
            self._submit(
                replacement["dispatch_id"],
                self._developer_report(
                    replacement, final, changed, commit_map=full_map
                ),
            )["state"],
            "reported",
        )
        self.assertEqual(
            self._decide(batch_id, "accept")["next_action"], "risk-assessment"
        )
        with self.assertRaisesRegex(coordinator.CoordinatorError, "risk assessment"):
            self._dispatch(batch_id, "qa", candidate=final)
        self._assess(batch_id, final, changed)
        self.assertEqual(self._batch_record(batch_id)["next_action"], "code-review")

    def test_checkpoint_does_not_authorize_a_new_start_without_resume(self) -> None:
        brief, _ = self._attested_checkpoint()
        with self.assertRaisesRegex(coordinator.CoordinatorError, "dispatched role"):
            coordinator.self_report_dispatch(
                self._args(
                    dispatch=brief["dispatch_id"],
                    model="sonnet",
                    worktree=str(self.worktree),
                )
            )

    def test_resumed_writer_rejects_progress_after_the_recorded_checkpoint(
        self,
    ) -> None:
        brief, checkpoint = self._attested_checkpoint()
        self._resume_writer(brief, checkpoint)
        self._developer_commit("uncheckpointed")
        with self.assertRaisesRegex(
            coordinator.CoordinatorError, checkpoint["commit_sha"]
        ):
            coordinator.self_report_dispatch(
                self._args(
                    dispatch=brief["dispatch_id"],
                    model="sonnet",
                    worktree=str(self.worktree),
                )
            )

    @file_ledger_source
    def test_resumed_writer_rejects_a_tampered_checkpoint_record(self) -> None:
        brief, checkpoint = self._attested_checkpoint()
        self._resume_writer(brief, checkpoint)
        entry = self._batch_record(brief["batch_id"])["checkpoints"][-1]
        path = self._records() / "checkpoints" / f"{entry['checkpoint_id']}.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["commit_sha"] = brief["snapshot_commit"]
        path.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(coordinator.CoordinatorError, "integrity check"):
            coordinator.self_report_dispatch(
                self._args(
                    dispatch=brief["dispatch_id"],
                    model="sonnet",
                    worktree=str(self.worktree),
                )
            )

    def test_committed_checkpoint_still_requires_unchanged_continuation_facts(
        self,
    ) -> None:
        brief, checkpoint = self._attested_checkpoint()
        checkpoint["risks"] = {"status": "present", "details": "changed risk scope"}
        with self.assertRaisesRegex(coordinator.CoordinatorError, "facts differ"):
            self._resume_writer(brief, checkpoint)

    def test_architect_starts_from_progress_preserved_by_a_replacement_batch(
        self,
    ) -> None:
        batch = self._create_batch()
        batch_id = batch["batch_id"]
        progress, _ = self._developer_commit("progress")

        architect = self._dispatch(batch_id, "architect", candidate=progress)["brief"]

        self.assertEqual(architect["snapshot_commit"], progress)
        self.assertIsNone(architect["risk_assessment_id"])
        self._start(architect["dispatch_id"])
        self._submit(
            architect["dispatch_id"], self._base_report(architect, "architect")
        )
        self._decide(batch_id, "accept")
        developer = self._dispatch(batch_id, "developer", candidate=progress)["brief"]
        self.assertEqual(developer["snapshot_commit"], progress)

    def test_continuation_after_critical_pressure_needs_a_checkpoint_and_a_new_model_attestation(
        self,
    ) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        brief = self._dispatch(batch["batch_id"], "developer")["brief"]
        self._start(brief["dispatch_id"])
        self._pressure(brief["dispatch_id"], 170_000)
        resume = {
            "dispatch": brief["dispatch_id"],
            "termination_reason": "rate_limit",
            "trigger": None,
            "measured_value": None,
            "file": None,
            "note": None,
            "approved_by": None,
            "approved_at": None,
        }

        with self.assertRaises(
            coordinator.CoordinatorError
        ):  # pressure alone is not a continuation
            coordinator.resume_dispatch(self._args(**resume))

        candidate, changed = self._developer_commit("pressure")
        package_id = self._batch_record(batch["batch_id"])["context_packages"][-1][
            "context_package_id"
        ]
        checkpoint = (
            workspace._prepare_agent_inbox(self.repo)
            / f"checkpoint-{brief['dispatch_id']}.json"
        )
        checkpoint.write_text(
            json.dumps(
                {
                    "dispatch_id": brief["dispatch_id"],
                    "commit_sha": candidate,
                    "changed_files": changed,
                    "remaining_definition_of_done": [],
                    "passing_checks": self._checks(brief),
                    "risks": {"status": "none", "details": ""},
                    "blockers": {"status": "none", "details": ""},
                    "context_package_id": package_id,
                }
            ),
            encoding="utf-8",
        )
        coordinator.checkpoint_dispatch(self._args(file=str(checkpoint)))
        coordinator.resume_dispatch(self._args(**resume))

        status = ledger_ops._load_dispatch_status(
            ledger_ops._state_root(self._args(), self.repo), brief["dispatch_id"]
        )
        self.assertNotIn(
            "model_self_report", status
        )  # a new session must attest its model again
        path = (
            workspace._prepare_agent_inbox(self.repo) / f"{brief['dispatch_id']}.json"
        )
        path.write_text(
            json.dumps(self._developer_report(brief, candidate, changed)),
            encoding="utf-8",
        )
        with self.assertRaises(coordinator.CoordinatorError):
            coordinator.submit_report(self._args(file=str(path)))
        coordinator.self_report_dispatch(
            self._args(
                dispatch=brief["dispatch_id"],
                model="sonnet",
                worktree=str(self.worktree),
            )
        )
        self.assertEqual(
            self._submit(
                brief["dispatch_id"], self._developer_report(brief, candidate, changed)
            )["state"],
            "reported",
        )

    # 2. attention state

    def test_a_long_queued_infrastructure_retry_sets_needs_attention_and_blocks_dispatch(
        self,
    ) -> None:
        self._patch_config(attention_policy={"retry_queue_seconds": 3600})
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        first = self._infra_blocked_and_retried(batch["batch_id"], candidate)
        evidence = self._evidence(first["dispatch_id"])
        routed = self._routing(self._batch_record(batch["batch_id"]))

        self.assertFalse(self._attention(batch["batch_id"])["needs_attention"])
        flagged = self._attention(batch["batch_id"], after=7200)

        self.assertTrue(flagged["needs_attention"])
        record = self._batch_record(batch["batch_id"])
        self.assertEqual(record["attention_reason"], "retry-queued-too-long")
        for field in (
            "attention_since",
            "last_safe_action",
            "recommended_human_action",
        ):
            self.assertTrue(record[field].strip(), field)
        self.assertEqual(
            (record["state"], record["next_action"]),
            ("awaiting-approval", "code-review"),
        )
        self.assertEqual(
            self._routing(record), routed
        )  # the candidate and the route are untouched
        self.assertEqual(self._evidence(first["dispatch_id"]), evidence)
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._dispatch(batch["batch_id"], "code-review", candidate=candidate)
        self.assertIn("attention", caught.exception.message.lower())
        self.assertEqual(
            len(self._batch_record(batch["batch_id"])["dispatches"]),
            len(record["dispatches"]),
        )

        self._resolve_attention(batch["batch_id"])

        self.assertFalse(self._batch_record(batch["batch_id"])["needs_attention"])
        self.assertFalse(
            self._attention(batch["batch_id"], after=7200)["needs_attention"]
        )  # acknowledged, not re-raised
        self.assertNotEqual(
            self._dispatch(batch["batch_id"], "code-review", candidate=candidate)[
                "dispatch_id"
            ],
            first["dispatch_id"],
        )
        self.assertEqual(self._evidence(first["dispatch_id"]), evidence)

    def test_repeated_infrastructure_retries_set_needs_attention(self) -> None:
        self._patch_config(attention_policy={"max_infrastructure_retries": 1})
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        self._infra_blocked_and_retried(batch["batch_id"], candidate, "transport")
        self.assertFalse(
            self._batch_record(batch["batch_id"]).get("needs_attention", False)
        )

        self._infra_blocked_and_retried(batch["batch_id"], candidate, "transport")

        record = self._batch_record(batch["batch_id"])
        self.assertTrue(record["needs_attention"])
        self.assertEqual(record["attention_reason"], "infrastructure-retry-repeated")
        self.assertEqual(record["state"], "awaiting-approval")
        with self.assertRaises(coordinator.CoordinatorError):
            self._dispatch(batch["batch_id"], "code-review", candidate=candidate)

    def test_the_third_consecutive_tooling_retry_sets_needs_attention(self) -> None:
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        candidate = self._accepted_candidate(batch["batch_id"])
        for _ in range(2):
            self._tooling_review(batch["batch_id"], candidate)
            self._decide(batch["batch_id"], "retry")
            self.assertFalse(
                self._batch_record(batch["batch_id"]).get("needs_attention", False)
            )
        third = self._tooling_review(batch["batch_id"], candidate)

        self._decide(batch["batch_id"], "retry")

        record = self._batch_record(batch["batch_id"])
        self.assertTrue(record["needs_attention"])
        self.assertEqual(record["attention_reason"], "tooling-retry-repeated")
        self.assertIn(
            "3 consecutive tooling retries", record["recommended_human_action"]
        )
        self.assertEqual(
            (record["state"], record["next_action"]),
            ("awaiting-approval", "code-review"),
        )
        self.assertEqual(self._routing(record)["route"], "tooling-retry")
        with self.assertRaises(coordinator.CoordinatorError) as caught:
            self._dispatch(batch["batch_id"], "code-review", candidate=candidate)
        self.assertIn("attention", caught.exception.message.lower())
        self.assertEqual(record["dispatches"][-1]["dispatch_id"], third["dispatch_id"])

    def test_an_unknown_retry_reason_sets_needs_attention_and_notifies_the_human_adapter(
        self,
    ) -> None:
        class Recorder:
            def __init__(self) -> None:
                self.events: list[extensions.AttentionEvent] = []

            def notify(self, event: extensions.AttentionEvent) -> None:
                self.events.append(event)

        recorder = Recorder()
        extensions.register("human_notifier", "test-recorder", recorder)
        self.addCleanup(extensions.unregister, "human_notifier", "test-recorder")
        self._patch_config(extensions={"human_notifier": "test-recorder"})
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        # A read-only stage is refused an unknown retry (no proven code defect); a blocked
        # developer with no structured evidence is the unknown retry that stays.
        self._blocked_developer_without_evidence(batch["batch_id"])

        decided = self._decide(batch["batch_id"], "retry")

        routing = self._assert_route(
            decided,
            role="developer",
            action="developer-retry",
            category="unknown",
            candidate=None,
            route="developer-retry",
        )
        self.assertEqual(routing["failure"]["domain"], "unknown")
        self.assertTrue(decided["needs_attention"])
        self.assertEqual(decided["attention_reason"], "unknown-reason")
        self.assertEqual(
            [(event.batch_id, event.reason) for event in recorder.events],
            [(batch["batch_id"], "unknown-reason")],
        )
        with self.assertRaises(coordinator.CoordinatorError):
            self._dispatch(batch["batch_id"], "developer")
        self._resolve_attention(batch["batch_id"])
        self.assertEqual(
            self._dispatch(batch["batch_id"], "developer")["brief"]["role"], "developer"
        )

    def test_a_broken_notification_adapter_never_blocks_the_attention_state(
        self,
    ) -> None:
        class Broken:
            def notify(self, event: extensions.AttentionEvent) -> None:
                raise RuntimeError("chat is down")

        extensions.register("human_notifier", "test-broken", Broken())
        self.addCleanup(extensions.unregister, "human_notifier", "test-broken")
        self._patch_config(extensions={"human_notifier": "test-broken"})
        batch = self._create_batch()
        self._accepted_architect(batch["batch_id"])
        self._blocked_developer_without_evidence(batch["batch_id"])

        decided = self._decide(batch["batch_id"], "retry")

        self.assertTrue(decided["needs_attention"])
        self.assertEqual(
            decided["attention_events"][-1]["notification"]["status"], "failed"
        )

    def test_a_stale_dispatch_sets_needs_attention_without_touching_its_brief_or_report(
        self,
    ) -> None:
        batch = self._create_batch()
        brief = self._live_architect(batch["batch_id"])
        brief_bytes = (
            self._records() / "dispatches" / f"{brief['dispatch_id']}.json"
        ).read_bytes()
        self._age_heartbeat(brief["dispatch_id"], 7200)

        flagged = self._attention(batch["batch_id"])

        self.assertTrue(flagged["needs_attention"])
        record = self._batch_record(batch["batch_id"])
        self.assertEqual(record["attention_reason"], "stale-dispatch")
        self.assertEqual(record["state"], "active")
        # Silence routes to evidence and recovery; abandon stays a separate human decision (#679).
        action = record["recommended_human_action"]
        for evidence in (
            "batch auto-report",
            "batch decision-packet",
            "ledger validate",
        ):
            self.assertIn(evidence, action)
        self.assertIn("dispatch cancel --runtime-stopped", action)
        self.assertIn("batch abandon is a separate human decision", action)
        self.assertEqual(record["dispatches"][0]["state"], "dispatched")
        self.assertEqual(
            (
                self._records() / "dispatches" / f"{brief['dispatch_id']}.json"
            ).read_bytes(),
            brief_bytes,
        )
        self._submit(
            brief["dispatch_id"], self._base_report(brief, "architect")
        )  # the worker may still report
        self.assertEqual(
            self._batch_record(batch["batch_id"])["dispatches"][0]["state"], "reported"
        )

    def test_a_stale_wait_event_also_sets_needs_attention(self) -> None:
        batch = self._create_batch()
        brief = self._live_architect(batch["batch_id"])
        self._age_heartbeat(brief["dispatch_id"], 7200)

        event = coordinator.wait_dispatch(
            self._args(
                dispatch=brief["dispatch_id"],
                timeout=1,
                poll_interval=1,
                stale_after=900,
            )
        )

        self.assertEqual(event["event"], "stale")
        record = self._batch_record(batch["batch_id"])
        self.assertEqual(
            (record["needs_attention"], record["attention_reason"], record["state"]),
            (True, "stale-dispatch", "active"),
        )

    def test_a_stale_fresh_registration_names_the_source_hashes_and_remedy(
        self,
    ) -> None:
        fields, _ = self._memory_dispatch_fixture()
        cases = {
            "changed": ("b" * 64, "CONTEXT.md has source_hash " + "b" * 64),
            "unavailable": (None, "CONTEXT.md is unavailable or revoked"),
        }
        for case, (actual, expected) in cases.items():
            stale = {
                "status": "stale",
                "memory_mismatch": {
                    "path": "CONTEXT.md",
                    "expected_source_hash": "a" * 64,
                    "actual_source_hash": actual,
                },
            }
            with self.subTest(case=case):
                with (
                    mock.patch.object(
                        dispatch, "_context_package_freshness", return_value=stale
                    ),
                    self.assertRaises(coordinator.CoordinatorError) as raised,
                ):
                    coordinator.create_dispatch(
                        self._args(propose=True, no_memory=False, **fields)
                    )
                message = str(raised.exception)
                self.assertIn(expected, message)
                self.assertIn("a" * 64, message)
                self.assertIn("harness memory rebuild", raised.exception.remedy)
                self.assertIn("--no-memory", raised.exception.remedy)

    def test_bypass_reuse_is_not_blocked_by_a_later_stale_enabled_package(self) -> None:
        import sqlite3

        fields, source_path = self._memory_dispatch_fixture()
        with mock.patch.object(sqlite3, "connect", wraps=sqlite3.connect) as connects:
            bypass = coordinator.create_dispatch(
                self._args(propose=True, no_memory=True, **fields)
            )
            coordinator.create_dispatch(
                self._args(propose=True, no_memory=False, **fields)
            )
            source_path.write_text("# Changed source")
            proposal = coordinator.create_dispatch(
                self._args(propose=True, no_memory=True, **fields)
            )
            self.assertEqual(
                proposal["context_package_freshness"]["context_package_id"],
                bypass["transition"]["context_package_id"],
            )
            self.assertEqual(proposal["context_package_freshness"]["status"], "fresh")
            created = coordinator.create_dispatch(
                self._args(
                    no_memory=True,
                    transition_digest=proposal["transition_digest"],
                    **fields,
                    **self._approval(),
                )
            )
            self.assertEqual(
                created["brief"]["context_package_id"],
                bypass["transition"]["context_package_id"],
            )
            self.assertEqual(
                connects.call_count,
                1,
                "bypass reuse cannot refresh a stale enabled package",
            )

    def test_a_developer_tooling_retry_restarts_with_the_closed_list_of_the_blocked_brief(
        self,
    ) -> None:
        _, first = self._fix_forward_brief()
        self._start(first["dispatch_id"])
        fix, _ = self._developer_commit("fix")
        base = self._batch_record(self.batch_id)["base_commit"]
        self._submit(
            first["dispatch_id"],
            self._developer_report(
                first,
                fix,
                git_utils._changed_files_between(self.repo, base, fix),
                commit_map=self._commit_map([(fix, first["commit_plan"][0])]),
                outcome="blocked",
                blockers={
                    "status": "present",
                    "details": "a hook blocked a legitimate check command",
                },
                checks_run=self._checks(first, "not_run"),
                tooling_blocker=dict(TOOLING_BLOCKER),
            ),
        )

        decided = self._decide(self.batch_id, "retry")
        restart = self._dispatch(self.batch_id, "developer")["brief"]

        routing = self._routing(decided)
        self.assertEqual(
            (routing["route"], routing["retry_item_ids"]),
            ("tooling-retry", self.RETRY_ITEMS),
        )
        self.assertEqual(decisions._developer_retry_count(decided), 1)
        self.assertEqual(restart["carried_items"], first["carried_items"])

        # The restart maps an item the blocked attempt closed to that attempt's commit.
        self._start(restart["dispatch_id"])
        again, changed = self._developer_commit("again")
        submitted = self._submit(
            restart["dispatch_id"],
            self._developer_report(
                restart,
                again,
                changed,
                commit_map=self._commit_map([(again, restart["commit_plan"][0])]),
                carried_item_closure=[
                    {"item_id": "coordinator-finding-1", "commits": [fix]},
                    {"item_id": "review-finding-1", "commits": [fix, again]},
                ],
            ),
        )
        self.assertEqual(submitted["state"], "reported")
        self.assertEqual(self._packet()["carried_items_gap"], [])

    def test_a_retry_without_commits_reports_blocked_and_gets_a_recovery_route(
        self,
    ) -> None:
        """Issue #1290: a developer-retry that needs no code change reports a truthful blocked
        report with an empty or absent commit_map; the batch then waits for a recovery decision
        instead of ending blocked (abandon-dead-end)."""
        for outcome, commit_map in (
            ("blocked", []),
            ("blocked", None),
            ("failed", []),
        ):
            with self.subTest(outcome=outcome, commit_map=commit_map):
                self._reset()
                self._patch_config(retry_policy={"max_developer_retries": 2})
                batch_id = self._create_batch()["batch_id"]
                self._accepted_architect(batch_id)
                _, (candidate,), changed = self._retried_developer_candidate(
                    batch_id, "x"
                )
                self._assess(batch_id, candidate, changed)
                retry = self._dispatch(batch_id, "developer", candidate=candidate)[
                    "brief"
                ]
                self._start(retry["dispatch_id"])
                report = self._developer_report(
                    retry,
                    candidate,
                    changed,
                    outcome=outcome,
                    blockers={
                        "status": "present",
                        "details": "the failed check is environmental; no change is needed",
                    },
                    commit_map=[],
                )
                if commit_map is None:
                    report.pop("commit_map")

                submitted = self._submit(retry["dispatch_id"], report)

                self.assertEqual(submitted["state"], "reported")
                self.assertNotIn(
                    self._batch_record(batch_id)["state"], {"blocked", "failed"}
                )
                decided = self._decide(batch_id, "retry", reason_category="code")
                self.assertEqual(decided["next_action"], "developer-retry")
