"""FMEA verification-route-empty-risk-diff (#1505): follow-up batch on an out-of-band commit
must not trap in the verification route, must report the FMEA on empty-diff risk assessment,
and recovers cleanly through a superseding batch."""

from __future__ import annotations

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.orchestration import coordinator
from harness.orchestration.core import git_utils
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow import rebase
from tests.orchestration.test_integration_record import PublishedBranch, _git


def _create_followup_batch(branch: PublishedBranch) -> tuple[str, str]:
    """Create and approve a follow-up batch on an already-published branch."""
    fx = branch.fixture
    batch = coordinator.create_batch(branch.args(**fx._batch_plan()))
    coordinator.approve_batch(
        branch.args(batch=batch["batch_id"], **fx._approval())
    )
    batch_id = str(batch["batch_id"])
    fx.batch_id = batch_id
    return batch_id, str(batch["branch_start_commit"])


def _blocked_developer_no_commit(
    branch: PublishedBranch, batch_id: str, commit_sha: str
) -> None:
    fx = branch.fixture
    brief = fx._dispatch(batch_id, "developer")["brief"]
    fx._start(brief["dispatch_id"])
    fx._submit(
        brief["dispatch_id"],
        fx._developer_report(
            brief,
            commit_sha,
            [],
            outcome="blocked",
            commit_map=[],
            blockers={
                "status": "present",
                "details": "tooling/environment blocker; commit already exists on branch",
            },
        ),
    )


@pytest.mark.fmea
def test_verification_route_empty_risk_diff_recovers_with_superseding_batch() -> None:
    branch = PublishedBranch()
    try:
        fx = branch.fixture
        branch.publish("base_change")

        # Step 2 (#1505): an out-of-band commit lands on the ticket branch outside a batch.
        extra = fx.worktree / "services" / "oob_fix.py"
        extra.parent.mkdir(parents=True, exist_ok=True)
        extra.write_text("FIXED = True\n", encoding="utf-8")
        _git(fx.worktree, "add", "-A")
        _git(fx.worktree, "commit", "-m", "fix: out-of-band test adjustment (#244)")
        oob_commit = _git(fx.worktree, "rev-parse", "HEAD")

        # Step 3: follow-up batch captures branch_start_commit == oob_commit.
        followup_id, branch_start = _create_followup_batch(branch)
        assert branch_start == oob_commit
        fx._accepted_architect(followup_id)

        # Step 4-5: blocked developer with no new commit must NOT enter the dead-end
        # verification route when retrying with verification-infrastructure.
        _blocked_developer_no_commit(branch, followup_id, oob_commit)
        decided = fx._decide(
            followup_id, "retry", reason_category="verification-infrastructure"
        )
        assert decided["next_action"] != "verification"
        assert fx._routing(decided)["route"] == "developer-retry"

        # Empty-diff risk assessment (e.g. an already-stuck follow-up batch or manual
        # `risk assess`) raises the catalogued FMEA with superseding-batch recovery.
        entry = find_entry(FmeaId.VERIFICATION_ROUTE_EMPTY_RISK_DIFF)
        assert entry is not None
        for changed_file in ([], ["services/oob_fix.py"]):
            with pytest.raises(CoordinatorError) as caught:
                coordinator.assess_risk(
                    branch.args(
                        batch=followup_id,
                        candidate_commit=oob_commit,
                        base_commit=None,
                        changed_file=changed_file,
                        developer_trigger=[],
                    )
                )
            assert caught.value.fmea is FmeaId.VERIFICATION_ROUTE_EMPTY_RISK_DIFF
            assert caught.value.remedy == entry.recovery

        # Recovery: abandon the follow-up batch and create a superseding batch so
        # batch_base falls back to the integration base and can verify & assess oob_commit.
        coordinator.abandon_batch(
            branch.args(
                batch=followup_id,
                reason="out-of-band commit already on branch_start_commit (#1505)",
                **fx._approval(),
            )
        )
        superseding = coordinator.create_batch(
            branch.args(
                **fx._batch_plan(),
                supersedes=followup_id,
                **fx._approval(),
            )
        )
        superseding_id = str(superseding["batch_id"])
        fx.batch_id = superseding_id
        coordinator.approve_batch(
            branch.args(batch=superseding_id, **fx._approval())
        )
        assert rebase.batch_base(branch.repo, superseding) != oob_commit

        # With superseding batch_base == integration_base, a blocked developer on oob_commit
        # now validly enters the verification route and passes risk assessment.
        _blocked_developer_no_commit(branch, superseding_id, oob_commit)
        routed = fx._decide(
            superseding_id, "retry", reason_category="verification-infrastructure"
        )
        assert (fx._routing(routed)["route"], routed["next_action"]) == (
            "verification",
            "verification",
        )
        verification = fx._dispatch(
            superseding_id, "verification", candidate=oob_commit
        )["brief"]
        fx._start(verification["dispatch_id"], checkout=fx.worktree)
        fx._submit(
            verification["dispatch_id"],
            fx._base_report(verification, "verification"),
        )
        accepted = fx._decide(superseding_id, "accept")
        assert accepted["next_action"] == "risk-assessment"

        base = rebase.batch_base(branch.repo, accepted)
        assert base is not None
        diff_files = git_utils._changed_files_between(branch.repo, base, oob_commit)
        assert "services/oob_fix.py" in diff_files
        fx._assess(superseding_id, oob_commit, diff_files)
        after = fx._batch_record(superseding_id)
        assert after["next_action"] in {"code-review", "qa"}
    finally:
        try:
            branch.close()
        finally:
            branch.fixture.doCleanups()


def test_followup_batch_with_own_commit_still_uses_verification_route_on_unchanged_retry() -> (
    None
):
    """A follow-up batch whose first developer DID commit a change on top of branch_start_commit
    still permits the #1306 verification route on a later unchanged retry."""
    branch = PublishedBranch()
    try:
        fx = branch.fixture
        branch.publish("base_change")

        followup_id, branch_start = _create_followup_batch(branch)
        fx._accepted_architect(followup_id)

        # First developer adds a real commit on top of branch_start_commit, then is retried.
        first_brief = fx._dispatch(followup_id, "developer")["brief"]
        fx._start(first_brief["dispatch_id"])
        candidate, _ = fx._developer_commit("followup_change")
        changed = git_utils._changed_files_between(branch.repo, branch_start, candidate)
        assert candidate != branch_start
        fx._submit(
            first_brief["dispatch_id"],
            fx._developer_report(
                first_brief,
                candidate,
                changed,
                outcome="blocked",
                blockers={"status": "present", "details": "code fix still needed"},
            ),
        )
        fx._decide(followup_id, "retry", reason_category="code")

        # Second developer retry stops on the unchanged candidate due to verification infra.
        _blocked_developer_no_commit(branch, followup_id, candidate)
        routed = fx._decide(
            followup_id, "retry", reason_category="verification-infrastructure"
        )
        assert (fx._routing(routed)["route"], routed["next_action"]) == (
            "verification",
            "verification",
        )
        verification = fx._dispatch(
            followup_id, "verification", candidate=candidate
        )["brief"]
        fx._start(verification["dispatch_id"], checkout=fx.worktree)
        fx._submit(
            verification["dispatch_id"],
            fx._base_report(verification, "verification"),
        )
        accepted = fx._decide(followup_id, "accept")
        assert accepted["next_action"] == "risk-assessment"

        diff_files = git_utils._changed_files_between(
            branch.repo, branch_start, candidate
        )
        assert diff_files == changed
        fx._assess(followup_id, candidate, diff_files)
        after = fx._batch_record(followup_id)
        assert after["next_action"] in {"code-review", "qa"}
    finally:
        try:
            branch.close()
        finally:
            branch.fixture.doCleanups()
