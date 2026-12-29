"""The mutation phase end to end: a real repository, the runtime store and real test runs (ADR 0054).

Nothing is staged after the review: ``qa run`` executes the gate and then the mutation phase in
clean-room checkouts of the candidate, and the coordinator decides the reports they wrote.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator

import pytest

from harness.gate_runner import stage_evidence
from harness.gate_runner.gate_runner import parse_evidence_trailer
from harness.orchestration import coordinator, operational_guards
from harness.orchestration.core import git_utils
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.mutation import MutationReport, parse
from harness.orchestration.workflow import decisions
from tests.orchestration._coordinator_harness import CoordinatorRetryRoutingBase, _git

CORE = "def within(x, limit):\n    return x <= limit\n"
STRONG = """\
from services.core import within


def test_edge():
    assert within(3, 3) is True
    assert within(4, 3) is False
"""
WEAK = "from services.core import within\n\n\ndef test_call():\n    within(1, 3)\n"
FAILING = STRONG + "    assert within(4, 3)\n"
ENDLESS = STRONG + "\n\nimport time\n\ntime.sleep(60)\n"


class Pipeline(CoordinatorRetryRoutingBase):
    """A batch of one Python module and its tests, driven to an accepted code review."""

    tests = STRONG

    def runTest(self) -> None:
        """Lets the fixture be built without a test method."""

    def policy(self, **mutation: object) -> None:
        value = {"qa_gate_commands": ["true"], "quality_metrics": {"mutation": mutation}}
        (self.repo / ".harness/project.json").write_text(json.dumps(value), encoding="utf-8")

    def _developer_commit(self, name: str) -> tuple[str, list[str]]:
        for path, text in (("services/core.py", CORE), ("tests/test_core.py", self.tests)):
            target = self.worktree / path
            target.parent.mkdir(exist_ok=True)
            target.write_text(text, encoding="utf-8")
        _git(self.worktree, "add", "-A")
        _git(self.worktree, "commit", "-m", f"feat: {name}")
        candidate = _git(self.worktree, "rev-parse", "HEAD")
        base = self._batch_record(self.batch_id)["base_commit"]
        return candidate, git_utils._changed_files_between(self.repo, base, candidate)

    def reviewed(self) -> str:
        batch_id = self._create_batch()["batch_id"]
        self._accepted_architect(batch_id)
        candidate = self._accepted_candidate(batch_id)
        self._reported_review(batch_id, candidate)
        self._decide(batch_id, "accept")
        return candidate

    def run_lane(self, role: str, candidate: str) -> tuple[JsonObject, JsonObject]:
        """Approve, run and read back one dispatch of the lane: its brief and its report."""
        brief: JsonObject = self._dispatch(self.batch_id, role, candidate=candidate)["brief"]
        result = coordinator.run_qa(
            argparse.Namespace(
                repo=str(self.repo),
                state_dir=None,
                dispatch=brief["dispatch_id"],
                lease_seconds=None,
            )
        )
        report: JsonObject = json.loads(
            self._stored(result["report"]).read_text(encoding="utf-8")
        )
        return brief, report

    def through_qa(self) -> str:
        candidate = self.reviewed()
        self.run_lane("qa", candidate)
        self._decide(self.batch_id, "accept")
        return candidate

    def assert_candidate_untouched(self, candidate: str) -> None:
        assert _git(self.worktree, "status", "--porcelain") == ""
        assert _git(self.worktree, "rev-parse", "HEAD") == candidate

    def engine_report(self, report: JsonObject) -> MutationReport:
        """The engine report, reached from the log of the lane as a reader of evidence does."""
        records = self._records()
        log = (records / "qa-artifacts" / f"{report['qa_artifact']['sha256']}.log").read_text(
            encoding="utf-8"
        )
        trailer = parse_evidence_trailer(log.splitlines())
        assert trailer is not None
        document = stage_evidence.parse((records / trailer[0]).read_text(encoding="utf-8"))
        stored = document.stages[-1].mutation_report
        assert stored is not None
        assert stored.to_json() == report["mutation"]["report"]
        return parse((records / stored.path).read_text(encoding="utf-8"))


@pytest.fixture
def pipeline() -> Iterator[Pipeline]:
    value = Pipeline()
    value.setUp()
    try:
        yield value
    finally:
        value.tearDown()


@pytest.mark.parametrize("mode", ["advisory", "blocking"])
def test_a_strong_suite_passes_the_phase_and_reaches_publish(
    pipeline: Pipeline, mode: str
) -> None:
    pipeline.policy(mode=mode)
    candidate = pipeline.through_qa()

    brief, report = pipeline.run_lane("mutation-qa", candidate)

    assert brief["verification_plan"]["stages"][0]["selection"] == "changed-files"
    assert (report["outcome"], report["mutation"]["result"]) == ("completed", "pass")
    engine = pipeline.engine_report(report)
    assert engine.scope_files == ("services/core.py",)
    assert (engine.score, engine.mode, engine.completeness) == (1.0, mode, "complete")
    pipeline.assert_candidate_untouched(candidate)
    pipeline._decide(pipeline.batch_id, "accept")
    published = pipeline._dispatch(
        pipeline.batch_id, "developer", purpose="publish", candidate=candidate
    )["brief"]
    assert (published["purpose"], published["candidate_commit"]) == ("publish", candidate)


def test_mode_off_offers_publish_right_after_qa(pipeline: Pipeline) -> None:
    pipeline.policy(mode="off")
    candidate = pipeline.through_qa()

    assert pipeline._batch_record(pipeline.batch_id)["next_action"] == "publish"
    with pytest.raises(CoordinatorError):
        pipeline._dispatch(pipeline.batch_id, "mutation-qa", candidate=candidate)
    pipeline._dispatch(pipeline.batch_id, "developer", purpose="publish", candidate=candidate)


def test_a_running_batch_keeps_the_policy_it_froze(pipeline: Pipeline) -> None:
    pipeline.policy(mode="advisory", min_score=0.5)
    candidate = pipeline.reviewed()
    frozen = pipeline._batch_record(pipeline.batch_id)
    pipeline.policy(mode="blocking", min_score=1.0, max_mutants=1)
    pipeline.run_lane("qa", candidate)
    pipeline._decide(pipeline.batch_id, "accept")

    brief, report = pipeline.run_lane("mutation-qa", candidate)

    digest = operational_guards.policy_digest(brief["mutation_policy"])
    assert brief["mutation_policy"] == frozen["mutation_policy"]
    assert digest == frozen["mutation_policy_sha256"] == report["mutation"]["policy_sha256"]
    assert (report["mutation"]["mode"], report["mutation"]["min_score"]) == ("advisory", 0.5)
    assert pipeline.engine_report(report).mode == "advisory"


def test_a_weak_suite_sends_the_developer_back_under_blocking(pipeline: Pipeline) -> None:
    pipeline.tests = WEAK
    pipeline.policy(mode="blocking")
    candidate = pipeline.through_qa()

    _, report = pipeline.run_lane("mutation-qa", candidate)
    routing = pipeline._routing(pipeline._decide(pipeline.batch_id, "retry"))

    assert (report["outcome"], report["mutation"]["score"]) == ("failed", 0.0)
    assert routing["next_action"] == "developer-retry"
    pipeline.assert_candidate_untouched(candidate)


@pytest.mark.parametrize("mode", ["advisory", "blocking"])
def test_an_unstable_baseline_blocks_without_a_mutant_or_a_developer_retry(
    pipeline: Pipeline, mode: str
) -> None:
    pipeline.tests = FAILING
    pipeline.policy(mode=mode)
    candidate = pipeline.through_qa()

    _, report = pipeline.run_lane("mutation-qa", candidate)
    routing = pipeline._routing(pipeline._decide(pipeline.batch_id, "retry"))

    assert (report["outcome"], report["mutation"]["reason"]) == ("blocked", "baseline-flaky")
    assert report["mutation"]["report"] is None
    assert (routing["route"], routing["next_action"]) == ("same-candidate-rerun", "mutation-qa")
    assert decisions._developer_retry_count(pipeline._batch_record(pipeline.batch_id)) == 0


@pytest.mark.parametrize(("mode", "outcome"), [("advisory", "completed"), ("blocking", "blocked")])
def test_a_stage_timeout_leaves_a_partial_report_and_no_cache(
    pipeline: Pipeline, mode: str, outcome: str
) -> None:
    pipeline.tests = ENDLESS
    pipeline.policy(mode=mode, stage_timeout_seconds=3)
    candidate = pipeline.through_qa()

    _, report = pipeline.run_lane("mutation-qa", candidate)

    assert (report["outcome"], report["mutation"]["reason"]) == (outcome, "partial")
    assert report["mutation"]["completeness"] == "partial"
    assert pipeline.engine_report(report).not_executed
    assert not (pipeline.repo / ".harness/.sandboxes/cache/mutation").exists()
    if outcome == "blocked":
        pipeline._decide(pipeline.batch_id, "retry")
        batch = pipeline._batch_record(pipeline.batch_id)
        assert batch["next_action"] == "mutation-qa"
        assert decisions._developer_retry_count(batch) == 0
    pipeline.assert_candidate_untouched(candidate)
