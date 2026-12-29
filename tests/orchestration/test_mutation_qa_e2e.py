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
from harness.orchestration.workflow import decisions, flow_execution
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


class FlowPipeline(Pipeline):
    """The same batch driven by the built-in ``builtin-backend`` flow (#1718)."""

    def _batch_plan(self) -> JsonObject:
        return {**super()._batch_plan(), "flow": "builtin-backend"}

    def flow_state(self) -> JsonObject:
        state: JsonObject = self._batch_record(self.batch_id)["flow_state"]
        return state

    def review_and_qa(self, candidate: str) -> None:
        self._reported_review(self.batch_id, candidate)
        self._decide(self.batch_id, "accept")
        self.run_lane("qa", candidate)
        self._decide(self.batch_id, "accept")

    def fixed_candidate(self, rejected: str) -> str:
        """An accepted developer commit on top of the ``rejected`` one."""
        brief = self._dispatch(self.batch_id, "developer")["brief"]
        self._start(brief["dispatch_id"])
        candidate, changed = self._developer_commit("strengthen the tests")
        commits = [rejected, candidate]
        self._submit(
            brief["dispatch_id"],
            self._developer_report(
                brief,
                candidate,
                changed,
                commit_map=[
                    {"commit_sha": sha, "plan_entry_id": brief["commit_plan"][0]["id"]}
                    for sha in commits
                ],
                dod_coverage=[{"dod_item": 1, "commits": commits}],
                divergence_justification="A fix commit follows the red mutation phase.",
            ),
        )
        self._decide(self.batch_id, "accept")
        self._assess(self.batch_id, candidate, changed)
        return candidate

    def publish(self, candidate: str) -> None:
        """Push the candidate through the publish command and accept its report."""
        brief = self._dispatch(
            self.batch_id, "developer", purpose="publish", candidate=candidate
        )["brief"]
        coordinator.publish_dispatch(
            self._args(dispatch=brief["dispatch_id"], remote="origin")
        )
        self._decide(self.batch_id, "accept")


@pytest.fixture
def pipeline() -> Iterator[Pipeline]:
    value = Pipeline()
    value.setUp()
    try:
        yield value
    finally:
        value.tearDown()


@pytest.fixture
def flow() -> Iterator[FlowPipeline]:
    value = FlowPipeline()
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


@pytest.mark.parametrize("mode", ["advisory", "blocking"])
def test_builtin_backend_runs_the_phase_between_qa_and_publish(
    flow: FlowPipeline, mode: str
) -> None:
    flow.policy(mode=mode)
    candidate = flow.through_qa()

    assert flow.flow_state()["current_stage"] == "mutation-qa"
    with pytest.raises(CoordinatorError, match="does not match current flow stage"):
        flow._dispatch(flow.batch_id, "developer", purpose="publish", candidate=candidate)
    _, report = flow.run_lane("mutation-qa", candidate)
    assert (report["outcome"], report["mutation"]["result"]) == ("completed", "pass")
    flow._decide(flow.batch_id, "accept")
    flow.publish(candidate)

    assert flow._batch_record(flow.batch_id)["state"] == "completed"
    assert flow.flow_state()["completed_candidate_commit"] == candidate


def test_builtin_backend_advisory_never_stops_a_weak_suite(flow: FlowPipeline) -> None:
    flow.tests = WEAK
    flow.policy(mode="advisory")
    candidate = flow.through_qa()

    _, report = flow.run_lane("mutation-qa", candidate)
    assert (report["outcome"], report["mutation"]["score"]) == ("completed", 0.0)
    flow._decide(flow.batch_id, "accept")

    assert flow.flow_state()["current_stage"] == "publish"
    flow.publish(candidate)


def test_builtin_backend_sends_a_red_phase_back_to_the_developer(flow: FlowPipeline) -> None:
    flow.tests = WEAK
    flow.policy(mode="blocking")
    rejected = flow.through_qa()
    brief, report = flow.run_lane("mutation-qa", rejected)
    assert report["outcome"] == "failed"
    # The automatic policy leaves this return to a human.
    batch = flow._batch_record(flow.batch_id)
    assert not flow_execution.assess_retry_safety(
        flow.repo, flow.state_dir, batch, brief, report=report
    ).safe

    flow._decide(flow.batch_id, "retry")

    state = flow.flow_state()
    assert state["history"][-1]["outcome"] == "changes_requested"
    assert (state["current_stage"], state["visits"]["developer"]) == ("developer", 2)
    flow.tests = STRONG
    candidate = flow.fixed_candidate(rejected)
    assert flow.flow_state()["current_stage"] == "code-review"
    flow.review_and_qa(candidate)
    assert flow.flow_state()["current_stage"] == "mutation-qa"
    flow.run_lane("mutation-qa", candidate)
    flow._decide(flow.batch_id, "accept")
    flow.publish(candidate)
    assert flow.flow_state()["completed_candidate_commit"] == candidate


def test_builtin_backend_limits_the_repeats_of_the_phase_on_one_candidate(
    flow: FlowPipeline,
) -> None:
    flow.tests = FAILING
    flow.policy(mode="blocking")
    candidate = flow.through_qa()
    for _ in range(2):
        flow.run_lane("mutation-qa", candidate)
        flow._decide(flow.batch_id, "retry")
    flow.run_lane("mutation-qa", candidate)

    with pytest.raises(CoordinatorError, match="retry budget is exhausted") as refused:
        flow._decide(flow.batch_id, "retry")

    assert "2 of 2" in refused.value.message
    batch = flow._batch_record(flow.batch_id)
    assert batch["flow_state"]["stage_retries"] == {"mutation-qa": 2}
    assert decisions._flow_mutation_repeats(batch, candidate) == 2
    assert decisions._flow_mutation_repeats(batch, "0" * 40) == 0


def test_builtin_backend_repeats_a_phase_without_a_verdict(flow: FlowPipeline) -> None:
    flow.tests = FAILING
    flow.policy(mode="blocking")
    candidate = flow.through_qa()
    _, report = flow.run_lane("mutation-qa", candidate)
    assert report["outcome"] == "blocked"

    flow._decide(flow.batch_id, "retry")

    state = flow.flow_state()
    assert (state["current_stage"], state["stage_retries"]) == ("mutation-qa", {"mutation-qa": 1})
    assert state["visits"]["developer"] == 1
    flow._dispatch(flow.batch_id, "mutation-qa", candidate=candidate)
