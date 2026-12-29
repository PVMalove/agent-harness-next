"""The route ``qa -> mutation-qa -> publish`` on a real ledger and real Git (ADR 0054, section 1)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import cast

import pytest

from harness.adapters.worker_common import Brief, validate_external_brief
from harness.orchestration import coordinator, mutation_phase
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.ledger import ledger_ops
from harness.orchestration.workflow import auto_policy, decisions
from harness.orchestration.workflow.batch_progress import batch_progress
from tests.orchestration._coordinator_harness import CoordinatorRetryRoutingBase

BLOCKED_DOMAINS = {
    "preparation-failed": "environment_preparation",
    "tool-failure": "tooling",
    "baseline-flaky": "infrastructure",
    "partial": "timeout",
    "no-decided-mutants": "tooling",
}


class Route(CoordinatorRetryRoutingBase):
    """A batch with a mutation policy and staged reports of the phase."""

    file_ledger = True

    def runTest(self) -> None:
        """Lets the fixture be built without a test method."""

    def configure(self, name: str, value: JsonObject) -> None:
        (self.repo / ".harness" / name).write_text(json.dumps(value), encoding="utf-8")

    def verified(self, mode: str, *, accept_qa: bool = True) -> str:
        """The candidate of a batch whose qa is accepted."""
        self.configure(
            "project.json",
            {"qa_gate_commands": ["true"], "quality_metrics": {"mutation": {"mode": mode}}},
        )
        batch_id = self._create_batch()["batch_id"]
        self._accepted_architect(batch_id)
        candidate = self._accepted_candidate(batch_id)
        self._reported_review(batch_id, candidate)
        self._decide(batch_id, "accept")
        self._reported_qa(batch_id, candidate)
        if accept_qa:
            self._decide(batch_id, "accept")
        return candidate

    def reported(
        self, candidate: str, reason: str | None = None, score: float | None = None
    ) -> JsonObject:
        """A new mutation-qa dispatch with the report the runner writes for these facts."""
        brief: JsonObject = self._dispatch(self.batch_id, "mutation-qa", candidate=candidate)[
            "brief"
        ]
        policy = brief["mutation_policy"]
        decided = mutation_phase.verdict(policy["mode"], reason, score, policy["min_score"])
        without = reason in mutation_phase.WITHOUT_REPORT
        stated = {"status": "present", "details": "описание"}
        none = {"status": "none", "details": ""}
        self._stage_report(
            self.batch_id,
            brief["dispatch_id"],
            self._base_report(
                brief,
                "mutation-qa",
                outcome=decided.outcome,
                checks_run=self._checks(brief, decided.check),
                risks=stated if decided.risk else none,
                blockers=none if decided.outcome == "completed" else stated,
                mutation={
                    "mode": policy["mode"],
                    "policy_sha256": brief["mutation_policy_sha256"],
                    "tool": "python-ast",
                    "reason": reason,
                    "completeness": None
                    if without
                    else "partial"
                    if reason == "partial"
                    else "complete",
                    "result": decided.check,
                    "score": score,
                    "min_score": policy["min_score"],
                    "report": None if without else {"path": "qa-artifacts/x", "sha256": "a" * 64},
                },
            ),
            via_qa_lane=True,
        )
        return brief

    def next_action(self) -> object:
        return self._batch_record(self.batch_id).get("next_action")

    def publish(self, candidate: str) -> JsonObject:
        return self._dispatch(
            self.batch_id, "developer", purpose="publish", candidate=candidate
        )


class FlowRoute(Route):
    """The same batch driven by the built-in ``builtin-backend`` flow."""

    def _batch_plan(self) -> JsonObject:
        return {**super()._batch_plan(), "flow": "builtin-backend"}


@pytest.fixture
def route(request: pytest.FixtureRequest) -> Iterator[Route]:
    value: Route = getattr(request, "param", Route)()
    value.setUp()
    try:
        yield value
    finally:
        value.tearDown()


def test_mode_off_goes_from_qa_straight_to_publish(route: Route) -> None:
    candidate = route.verified("off")

    assert route.next_action() == "publish"
    assert route.publish(candidate)["brief"]["purpose"] == "publish"


@pytest.mark.parametrize("mode", ["advisory", "blocking"])
def test_an_active_mode_puts_its_own_approved_dispatch_before_publish(
    route: Route, mode: str
) -> None:
    candidate = route.verified(mode)
    batch = route._batch_record(route.batch_id)
    assert route.next_action() == "mutation-qa"
    with pytest.raises(CoordinatorError):
        route.publish(candidate)

    proposal = route._propose(route.batch_id, "mutation-qa", candidate=candidate)
    brief = route.reported(candidate, score=1.0)

    digest = batch["mutation_policy_sha256"]
    assert proposal["transition"]["mutation_policy_sha256"] == digest
    assert brief["transition"]["mutation_policy_sha256"] == digest
    assert brief["transition_digest"] == proposal["transition_digest"]
    assert (brief["mutation_policy"], brief["mutation_policy_sha256"]) == (
        batch["mutation_policy"],
        digest,
    )
    assert brief["verification_commands"] == ["mutation-qa python-ast"]
    assert brief["access"] == "read-only"

    route._decide(route.batch_id, "accept")
    assert route.next_action() == "publish"
    assert route.publish(candidate)["brief"]["purpose"] == "publish"


def test_the_phase_waits_for_an_accepted_qa(route: Route) -> None:
    candidate = route.verified("blocking", accept_qa=False)

    with pytest.raises(CoordinatorError):
        route._dispatch(route.batch_id, "mutation-qa", candidate=candidate)


def test_no_worker_and_no_hand_carries_the_phase(route: Route) -> None:
    candidate = route.verified("advisory")
    brief: JsonObject = route._dispatch(route.batch_id, "mutation-qa", candidate=candidate)[
        "brief"
    ]

    with pytest.raises(CoordinatorError, match="clean-room QA runner"):
        route._submit(brief["dispatch_id"], route._base_report(brief, "mutation-qa"))
    with pytest.raises(CoordinatorError, match="clean-room QA lane"):
        route._send(brief["dispatch_id"])
    with pytest.raises(ValueError, match="role mutation-qa requires"):
        validate_external_brief(cast(Brief, brief), route.repo)


def test_a_container_configured_later_refuses_the_phase(route: Route) -> None:
    candidate = route.verified("blocking")
    route.configure("orchestration.json", {"operations": {"mutation_qa": {"resources": {"cpus": 1}}}})

    with pytest.raises(CoordinatorError, match="operations.mutation_qa.resources"):
        route._propose(route.batch_id, "mutation-qa", candidate=candidate)


@pytest.mark.parametrize(("reason", "domain"), BLOCKED_DOMAINS.items())
def test_a_blocked_run_repeats_the_phase_without_a_developer_retry(
    route: Route, reason: str, domain: str
) -> None:
    candidate = route.verified("blocking")
    route.reported(candidate, reason)
    with pytest.raises(CoordinatorError):
        route._decide(route.batch_id, "accept")

    routing = route._routing(route._decide(route.batch_id, "retry"))

    assert (routing["route"], routing["next_action"], routing["candidate_commit"]) == (
        "same-candidate-rerun",
        "mutation-qa",
        candidate,
    )
    assert routing["reason_category"] == "verification-infrastructure"
    assert routing["failure"]["domain"] == domain
    assert decisions._developer_retry_count(route._batch_record(route.batch_id)) == 0


def test_the_repeats_of_the_phase_have_their_own_budget(route: Route) -> None:
    candidate = route.verified("blocking")
    for _ in range(2):
        route.reported(candidate, "partial")
        route._decide(route.batch_id, "retry")
    route.reported(candidate, "partial")

    with pytest.raises(CoordinatorError, match="retry budget is exhausted") as caught:
        route._decide(route.batch_id, "retry")

    batch = route._batch_record(route.batch_id)
    assert "2 of 2" in caught.value.message
    assert decisions._developer_retry_count(batch) == 0
    assert not batch.get("needs_attention")


def test_a_low_score_sends_the_developer_back_only_under_blocking(route: Route) -> None:
    candidate = route.verified("blocking")
    route.reported(candidate, score=0.1)

    routing = route._routing(route._decide(route.batch_id, "retry"))

    assert (routing["next_action"], routing["failure"]["domain"]) == (
        "developer-retry",
        "code_test",
    )
    assert decisions._developer_retry_count(route._batch_record(route.batch_id)) == 1
    segments = {
        item["role"]: item
        for item in batch_progress(route._batch_record(route.batch_id))["segments"]
    }
    route._dispatch(route.batch_id, "developer")
    after = {
        item["role"]: item
        for item in batch_progress(route._batch_record(route.batch_id))["segments"]
    }
    assert segments["mutation-qa"]["status"] == "rejected"
    assert after["developer"]["attempts"] == segments["developer"]["attempts"] + 1
    assert after["publish"]["attempts"] == 0


@pytest.mark.parametrize(
    ("reason", "score"),
    [(None, 0.1), ("partial", None), ("no-decided-mutants", None), ("no-mutants-in-scope", None)],
)
def test_an_advisory_finding_is_accepted_and_reaches_publish(
    route: Route, reason: str | None, score: float | None
) -> None:
    candidate = route.verified("advisory")
    brief = route.reported(candidate, reason, score)
    evidence = route._report_evidence(route.batch_id, brief["dispatch_id"])
    report = coordinator._read_object(route._records() / str(evidence["report"]), "report")

    choice = auto_policy.category(
        "mutation-qa",
        report,
        brief,
        scope_warnings=[],
        block_bypass=False,
        candidate_moved=False,
        pressure_recorded=False,
    )
    route._decide(route.batch_id, "accept")

    assert choice.decision == "accept"
    assert route.publish(candidate)["brief"]["purpose"] == "publish"


@pytest.mark.parametrize(("mode", "published"), [("advisory", True), ("blocking", False)])
def test_a_conditional_accept_holds_publish_only_under_blocking(
    route: Route, mode: str, published: bool
) -> None:
    candidate = route.verified(mode)
    route.reported(candidate, "tool-failure")

    batch = route._decide(
        route.batch_id,
        "accept-conditional",
        note="the interpreter of the host is broken",
        infrastructure_failure=True,
    )

    condition = batch["conditions"][-1]
    if published:
        assert (condition["status"], condition["closed_by"]) == (
            "closed",
            "mutation-mode:advisory",
        )
        assert route.publish(candidate)["brief"]["purpose"] == "publish"
    else:
        assert condition["status"] == "open"
        with pytest.raises(CoordinatorError, match="mutation-qa"):
            route.publish(candidate)


def _rewind(route: Route) -> JsonObject:
    return coordinator.rewind_batch(
        route._args(
            batch=route.batch_id, to="mutation-qa", note="run the phase again", **route._approval()
        )
    )


@pytest.mark.parametrize("route", [Route, FlowRoute], indirect=True)
def test_a_rewind_repeats_the_phase_that_a_condition_left_open(route: Route) -> None:
    candidate = route.verified("blocking")
    route.reported(candidate, "tool-failure")
    route._decide(
        route.batch_id,
        "accept-conditional",
        note="the interpreter of the host is broken",
        infrastructure_failure=True,
    )

    assert _rewind(route)["next_action"] == "mutation-qa"
    route.reported(candidate, score=1.0)
    route._decide(route.batch_id, "accept")

    assert route.publish(candidate)["brief"]["purpose"] == "publish"


def test_a_batch_without_the_phase_has_no_such_gate_to_rewind_to(route: Route) -> None:
    route.verified("off")

    with pytest.raises(CoordinatorError, match="froze no mutation policy"):
        _rewind(route)


def test_the_status_of_the_batch_names_the_command_of_the_lane(route: Route) -> None:
    from harness.orchestration.recovery_status.resume import _next_transition

    candidate = route.verified("blocking")
    brief: JsonObject = route._dispatch(route.batch_id, "mutation-qa", candidate=candidate)[
        "brief"
    ]
    survey = type("Survey", (), {"batch": route._batch_record(route.batch_id)})
    root = ledger_ops._state_root(route._args(), route.repo)

    command = _next_transition(root, survey)  # type: ignore[arg-type]

    assert command is not None
    assert command["command"] == f"qa run --dispatch {brief['dispatch_id']}"
