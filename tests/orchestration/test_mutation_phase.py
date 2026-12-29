"""Pure rules of the ``mutation-qa`` phase: its verdict, its brief and its report (ADR 0054)."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import cast

import pytest

from harness.health.mutation_policy import DEFAULTS
from harness.orchestration import contract, mutation_phase, operational_guards
from harness.orchestration.core.constants import RUNNER_OWNED_ROLES
from harness.orchestration.core.utils import JsonObject
from harness.orchestration.mutation import MutationReport

CANDIDATE = "a" * 40
COMMAND = "mutation-qa python-ast"
REPORT = {"path": "qa-artifacts/x.mutation-report.json", "sha256": "c" * 64}

# reason, score, then (check, outcome, risk) under blocking and under advisory
VERDICTS = [
    ("preparation-failed", None, ("not_run", "blocked", False), ("not_run", "blocked", False)),
    ("tool-failure", None, ("not_run", "blocked", False), ("not_run", "blocked", False)),
    ("baseline-flaky", None, ("not_run", "blocked", False), ("not_run", "blocked", False)),
    ("partial", None, ("not_run", "blocked", False), ("not_run", "completed", True)),
    ("partial", 1.0, ("not_run", "blocked", False), ("not_run", "completed", True)),
    ("no-decided-mutants", None, ("not_run", "blocked", False), ("not_run", "completed", True)),
    (
        "no-mutants-in-scope",
        None,
        ("not_run", "completed", False),
        ("not_run", "completed", False),
    ),
    (None, 0.69, ("fail", "failed", False), ("fail", "completed", True)),
    (None, 0.7, ("pass", "completed", False), ("pass", "completed", False)),
]


@pytest.mark.parametrize(("reason", "score", "blocking", "advisory"), VERDICTS)
def test_the_verdict_table_of_the_phase(
    reason: str | None,
    score: float | None,
    blocking: tuple[str, str, bool],
    advisory: tuple[str, str, bool],
) -> None:
    for mode, expected in (("blocking", blocking), ("advisory", advisory)):
        assert mutation_phase.verdict(mode, reason, score, 0.7) == mutation_phase.Verdict(
            *expected
        )


def test_the_verdict_table_covers_every_reason() -> None:
    assert {row[0] for row in VERDICTS} - {None} == set(mutation_phase.REASONS)


class _Engine:
    def __init__(self, outcomes: list[str], not_executed: tuple[str, ...] = ()) -> None:
        self.mutants = [type("Mutant", (), {"outcome": item}) for item in outcomes]
        self.not_executed = not_executed
        self.denominator = sum(
            item in ("killed", "survived", "no_coverage") for item in outcomes
        )


@pytest.mark.parametrize(
    ("outcomes", "not_executed", "reason"),
    [
        (["killed"], (), None),
        (["killed"], ("x",), "partial"),
        ([], ("x",), "partial"),
        (["timeout", "error"], (), "no-decided-mutants"),
        (["equivalent", "timeout"], (), "no-decided-mutants"),
        (["equivalent"], (), "no-mutants-in-scope"),
        ([], (), "no-mutants-in-scope"),
    ],
)
def test_the_reason_tells_a_broken_run_from_an_empty_scope(
    outcomes: list[str], not_executed: tuple[str, ...], reason: str | None
) -> None:
    report = cast(MutationReport, _Engine(outcomes, not_executed))

    assert mutation_phase.reason_of(report) == reason


def _policy(mode: str = "blocking") -> JsonObject:
    return {**copy.deepcopy(DEFAULTS), "mode": mode}


def _batch(mode: str = "blocking") -> JsonObject:
    policy = _policy(mode)
    return {
        "mutation_policy": policy,
        "mutation_policy_sha256": operational_guards.policy_digest(policy),
    }


def _brief(mode: str = "blocking") -> JsonObject:
    return {
        "role": "mutation-qa",
        "candidate_commit": CANDIDATE,
        **_batch(mode),
        "verification_plan": {
            "role": "mutation-qa",
            "candidate_sha": CANDIDATE,
            "stages": [
                {
                    "kind": "mutation",
                    "argv": ["mutation-qa", "python-ast"],
                    "timeout_seconds": 300,
                }
            ],
        },
    }


def test_a_brief_with_the_policy_of_its_batch_is_accepted() -> None:
    assert mutation_phase.brief_problem(_brief(), _batch()) is None
    assert mutation_phase.brief_problem({"role": "qa"}, _batch()) is None


@pytest.mark.parametrize(
    ("change", "named"),
    [
        (lambda brief: brief.update(role="qa"), "only a mutation-qa brief"),
        (lambda brief: brief.pop("mutation_policy"), "does not match"),
        (
            lambda brief: (brief.pop("mutation_policy"), brief.pop("mutation_policy_sha256")),
            "needs mutation_policy",
        ),
        (lambda brief: brief["mutation_policy"].update(min_score=0), "does not match"),
        (lambda brief: brief.update(_batch("advisory")), "its batch froze"),
        (lambda brief: brief.pop("verification_plan"), "verification_plan"),
        (
            lambda brief: brief["verification_plan"]["stages"][0].update(timeout_seconds=1),
            "verification_plan",
        ),
        (
            lambda brief: brief["verification_plan"].update(candidate_sha="b" * 40),
            "verification_plan",
        ),
    ],
)
def test_a_brief_that_left_the_frozen_policy_is_refused(
    change: Callable[[JsonObject], object], named: str
) -> None:
    brief = _brief()
    change(brief)

    problem = mutation_phase.brief_problem(brief, _batch())

    assert problem is not None and named in problem


def _report(mode: str = "blocking", **section: object) -> JsonObject:
    """A report as the runner writes it: the check, outcome and risks follow the verdict."""
    fields: JsonObject = {
        "mode": mode,
        "policy_sha256": _batch(mode)["mutation_policy_sha256"],
        "tool": "python-ast",
        "reason": None,
        "completeness": "complete",
        "score": 1.0,
        "min_score": 0.7,
        "report": REPORT,
        **section,
    }
    decided = mutation_phase.verdict(mode, fields["reason"], fields["score"], 0.7)
    fields.setdefault("result", decided.check)
    return {
        "outcome": decided.outcome,
        "checks_run": [{"command": COMMAND, "result": decided.check, "evidence": "x"}],
        "risks": {"status": "present", "details": "x"}
        if decided.risk
        else {"status": "none", "details": ""},
        "mutation": fields,
    }


@pytest.mark.parametrize("mode", ["blocking", "advisory"])
@pytest.mark.parametrize(
    "section",
    [
        {},
        {"score": 0.1},
        {"reason": "partial", "completeness": "partial"},
        {"reason": "no-decided-mutants", "score": None},
        {"reason": "no-mutants-in-scope", "score": None},
        {"reason": "baseline-flaky", "score": None, "completeness": None, "report": None},
    ],
)
def test_a_report_that_follows_the_verdict_is_accepted(mode: str, section: JsonObject) -> None:
    assert mutation_phase.report_problem(_report(mode, **section), _brief(mode)) is None


@pytest.mark.parametrize(
    ("report", "named"),
    [
        ({**_report(), "mutation": None}, "must have exactly"),
        (_report(extra=1), "must have exactly"),
        (_report(min_score=0.1), "min_score"),
        (_report(policy_sha256="0" * 64), "policy_sha256"),
        (_report(reason="slow", score=None), "reason"),
        (_report(score=float("nan")), "score"),
        (_report(score=None), "score contradicts"),
        (_report(reason="no-mutants-in-scope"), "score contradicts"),
        (_report(completeness="partial"), "completeness"),
        (_report(report=None), "report must reference"),
        (_report(report={"path": "x", "sha256": "short"}), "report must reference"),
        (_report(result="fail"), "check result pass"),
        ({**_report(), "outcome": "blocked"}, "outcome completed"),
    ],
)
def test_a_report_that_contradicts_its_facts_is_refused(report: JsonObject, named: str) -> None:
    problem = mutation_phase.report_problem(report, _brief())

    assert problem is not None and named in problem


def test_an_advisory_finding_must_state_its_risk() -> None:
    report = {**_report("advisory", score=0.1), "risks": {"status": "none", "details": ""}}

    problem = mutation_phase.report_problem(report, _brief("advisory"))

    assert problem is not None and "risks" in problem


def test_only_the_phase_reports_a_mutation_section() -> None:
    problem = mutation_phase.report_problem(_report(), {"role": "qa"})

    assert problem is not None and "belongs only to" in problem
    assert mutation_phase.report_problem({}, {"role": "qa"}) is None


def test_the_phase_accepts_only_the_command_of_its_plan() -> None:
    source = {"verification_commands": ["make verify"], "pre_qa_commands": ["make lint"]}

    accepted = contract.accepted_verification_commands(
        source, "mutation-qa", "work", brief=_brief()
    )

    assert accepted == [[COMMAND]]
    assert contract.accepted_verification_commands(source, "mutation-qa", "work") == []


def test_the_phase_takes_the_assignment_of_qa_unless_it_has_its_own() -> None:
    def plan(model: str) -> JsonObject:
        return {"runtimes": {"claude": {"profiles": ["p"], "model": model, "effort": "high"}}}

    profile = {"capabilities": ["independent-verification"]}
    role = {
        "name": "mutation-qa",
        "mode": "read-only",
        "required_capabilities": ["independent-verification"],
    }
    config: JsonObject = {
        "provider_profiles": {"p": profile},
        "assignment_plans": {"qa": plan("haiku")},
    }

    assert contract.resolve_assignment(config, role, "mutation-qa", "claude")["model"] == "haiku"
    config["assignment_plans"]["mutation-qa"] = plan("sonnet")
    assert contract.resolve_assignment(config, role, "mutation-qa", "claude")["model"] == "sonnet"


def test_the_runner_owned_roles_share_the_qa_operation() -> None:
    from harness.orchestration import runtime_access

    assert RUNNER_OWNED_ROLES == ("qa", "mutation-qa")
    assert {runtime_access.dispatch_operation(role, "work") for role in RUNNER_OWNED_ROLES} == {
        "qa"
    }
