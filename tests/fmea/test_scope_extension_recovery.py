"""FMEA report-plan-outside-scope, report-changed-files-outside-scope, scope-extension-pending (ADR 0045).

A path the work needs beyond the batch scope is named in the report's ``scope_extension``; the batch
keeps its id and gets the path appended to ``scope_extensions``.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator

import pytest

from harness.fmea.ids import FmeaId
from harness.json_types import JsonObject
from harness.orchestration import coordinator
from harness.orchestration.core.scope import effective_allowed_paths
from harness.orchestration.core.utils import CoordinatorError
from harness.orchestration.workflow import decisions
from harness.orchestration.workflow.reports import (
    _validate_report,
    _validate_reported_commit_plan,
)
from tests.fmea._helpers import assert_fmea as _assert_fmea
from tests.orchestration import test_coordinator as coordinator_tests

PLAN = [
    {
        "id": "registry",
        "summary": "register the service",
        "expected_paths": ["services/x.py", "harness/registry.py"],
        "covers": [1],
    }
]
EXTENSION = {
    "paths": ["harness/registry.py"],
    "reason": "the service must be registered",
}


@pytest.mark.fmea
def test_report_plan_outside_scope_recovers_with_a_scope_extension() -> None:
    dispatch: JsonObject = {
        "role": "architect",
        "definition_of_done": ["register the service"],
        "allowed_paths": ["services/**"],
    }

    with pytest.raises(CoordinatorError) as caught:
        _validate_reported_commit_plan({"commit_plan": PLAN}, dispatch, None)
    _assert_fmea(caught.value, FmeaId.REPORT_PLAN_OUTSIDE_SCOPE)
    assert "harness/registry.py" in caught.value.message

    _validate_reported_commit_plan(
        {"commit_plan": PLAN, "scope_extension": EXTENSION}, dispatch, None
    )


@pytest.mark.fmea
def test_report_changed_files_outside_scope_recovers_inside_the_write_paths() -> None:
    dispatch: JsonObject = {
        "dispatch_id": "dispatch-1",
        "ticket": "#1",
        "role": "conflict-resolver",
        "verification_commands": ["true"],
        "write_paths": ["services/**"],
    }
    report: JsonObject = {
        "dispatch_id": "dispatch-1",
        "ticket": "#1",
        "role": "conflict-resolver",
        "outcome": "completed",
        "output": "resolved",
        "commit_sha": "a" * 40,
        "changed_files": ["services/x.py", "harness/registry.py"],
        "checks_run": [{"command": "true", "result": "pass", "evidence": "exit 0"}],
        "risks": {"status": "none", "details": ""},
        "blockers": {"status": "none", "details": ""},
        "next_coordinator_action": "accept",
        "report_language": "ru",
    }
    role: JsonObject = {"mode": "write", "name": "conflict-resolver"}

    with pytest.raises(CoordinatorError) as caught:
        _validate_report(report, dispatch, role)
    _assert_fmea(caught.value, FmeaId.REPORT_CHANGED_FILES_OUTSIDE_SCOPE)
    assert "harness/registry.py" in caught.value.message

    inside = copy.deepcopy(report)
    inside["changed_files"] = ["services/x.py"]
    _validate_report(inside, dispatch, role)


@pytest.fixture
def narrow_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[coordinator_tests.CoordinatorRetryRoutingTests]:
    """A file-ledger fixture whose batch plan allows only ``services/**``."""
    fixture = coordinator_tests.CoordinatorRetryRoutingTests()
    fixture.file_ledger = True
    fixture.setUp()
    plan = fixture._batch_plan()
    monkeypatch.setattr(
        fixture,
        "_batch_plan",
        lambda: {
            **plan,
            "allowed_path": ["services/**"],
            "definition_of_done": ["register the service"],
        },
    )
    try:
        yield fixture
    finally:
        fixture.tearDown()
        # Undo the fixture's patches (addCleanup), or they leak into the next tests of the worker.
        fixture.doCleanups()


@pytest.fixture
def narrow_batch(
    narrow_plan: coordinator_tests.CoordinatorRetryRoutingTests,
) -> tuple[coordinator_tests.CoordinatorRetryRoutingTests, str, JsonObject]:
    fixture = narrow_plan
    batch_id = fixture._create_batch()["batch_id"]
    brief = fixture._dispatch(batch_id, "architect")["brief"]
    fixture._start(brief["dispatch_id"])
    report = {
        **fixture._base_report(brief, "architect"),
        "commit_plan": PLAN,
        "scope_extension": EXTENSION,
    }
    fixture._submit(brief["dispatch_id"], report)
    return fixture, batch_id, brief


@pytest.mark.fmea
def test_scope_extension_pending_recovers_in_the_same_batch(
    narrow_batch: tuple[
        coordinator_tests.CoordinatorRetryRoutingTests, str, JsonObject
    ],
) -> None:
    fixture, batch_id, _ = narrow_batch

    with pytest.raises(CoordinatorError) as caught:
        fixture._decide(batch_id, "accept")
    _assert_fmea(caught.value, FmeaId.SCOPE_EXTENSION_PENDING)

    extended = coordinator.extend_scope(
        fixture._args(batch=batch_id, **fixture._approval())
    )
    assert extended["batch_id"] == batch_id
    assert extended["added_paths"] == ["harness/registry.py"]

    fixture._decide(batch_id, "accept")
    batch = coordinator._load_batch(fixture.state_dir, batch_id)
    assert effective_allowed_paths(batch) == ["services/**", "harness/registry.py"]
    assert batch["allowed_paths"] == ["services/**"]
    developer = fixture._dispatch(batch_id, "developer")["brief"]
    assert "harness/registry.py" in developer["write_paths"]


def test_the_auto_policy_extends_the_scope_without_a_human() -> None:
    fixture = coordinator_tests.CoordinatorRetryRoutingTests()
    fixture.file_ledger = True
    fixture.setUp()
    try:
        fixture._auto_batch(
            allowed_path=["services/**"], definition_of_done=["register the service"]
        )
        architect = fixture._auto_dispatch("architect")
        fixture._start(architect["dispatch_id"])
        # The report submit chain of the auto policy extends the scope and accepts the report.
        fixture._submit(
            architect["dispatch_id"],
            {
                **fixture._base_report(architect, "architect"),
                "commit_plan": PLAN,
                "scope_extension": EXTENSION,
            },
        )

        batch = fixture._batch_record(fixture.batch_id)
        decision = batch["dispatches"][0]["decision"]
        assert (decision["decision"], decision["approved_by"]) == (
            "accept",
            "policy:auto",
        )
        assert batch.get("auto_stop") is None
        assert effective_allowed_paths(batch) == ["services/**", "harness/registry.py"]
        [extension] = batch["scope_extensions"]
        assert (extension["approver"], extension["approved_by"]) == (
            "policy",
            "policy:auto",
        )
        assert extension["dispatch_id"] == architect["dispatch_id"]
    finally:
        fixture.tearDown()
        # `_auto_batch` patches config._config with addCleanup: undo it for the next tests.
        fixture.doCleanups()


@pytest.mark.parametrize("file_ledger", [True, False])
def test_a_standalone_auto_decide_extends_the_scope_before_the_commit_plan_gate(
    file_ledger: bool,
) -> None:
    # Issue #1345: a report with risks is not accepted by the report submit chain, so the
    # separate batch auto-decide decides it and must not stop at the commit-plan gate.
    fixture = coordinator_tests.CoordinatorRetryRoutingTests()
    fixture.file_ledger = file_ledger
    fixture.setUp()
    try:
        fixture._auto_batch(
            allowed_path=["services/**"], definition_of_done=["register the service"]
        )
        architect = fixture._auto_dispatch("architect")
        fixture._start(architect["dispatch_id"])
        fixture._submit(
            architect["dispatch_id"],
            {
                **fixture._base_report(architect, "architect"),
                "commit_plan": PLAN,
                "scope_extension": EXTENSION,
                "risks": {"status": "present", "details": "the registry is shared"},
            },
        )
        assert (
            "decision" not in fixture._batch_record(fixture.batch_id)["dispatches"][0]
        )

        decided = fixture._auto_decide()

        assert decided["stop"] is None
        assert decided["decision"] == "accept"
        batch = fixture._batch_record(fixture.batch_id)
        assert effective_allowed_paths(batch) == ["services/**", "harness/registry.py"]
        [extension] = batch["scope_extensions"]
        assert (extension["approver"], extension["approved_by"]) == (
            "policy",
            "policy:auto",
        )
    finally:
        fixture.tearDown()
        fixture.doCleanups()


@pytest.mark.parametrize("file_ledger", [True, False])
def test_auto_decide_retries_a_developer_blocked_on_a_scope_extension(
    file_ledger: bool,
) -> None:
    # Issue #1377: the developer is blocked only because it needs a path outside the batch scope.
    # The auto policy appends the path inside the writer's ceiling and retries the developer with
    # a structured reason instead of stopping on an unknown one.
    fixture = coordinator_tests.CoordinatorRetryRoutingTests()
    fixture.file_ledger = file_ledger
    fixture.setUp()
    try:
        developer = fixture._auto_developer_brief(
            allowed_path=["services/**"], definition_of_done=["register the service"]
        )
        candidate, changed = fixture._developer_commit("x")
        fixture._submit(
            developer["dispatch_id"],
            fixture._developer_report(
                developer,
                candidate,
                changed,
                outcome="blocked",
                blockers={
                    "status": "present",
                    "details": "the service must also be registered in harness/registry.py",
                },
                checks_run=fixture._checks(developer, "not_run"),
                scope_extension=EXTENSION,
            ),
        )

        decided = fixture._auto_decide()

        assert decided["stop"] is None
        assert (decided["decision"], decided["route"]) == ("retry", "developer-retry")
        routing = decided["auto_decision"]["evidence"]["route_preview"]
        assert (routing["reason_category"], routing["failure"]["domain"]) == (
            "requirements",
            "code_test",
        )
        # The retry spends retry_policy.max_developer_retries: the budget bounds repeated requests.
        assert decisions.spends_developer_budget(routing)
        batch = fixture._batch_record(fixture.batch_id)
        assert batch.get("auto_stop") is None
        assert effective_allowed_paths(batch) == ["services/**", "harness/registry.py"]
        [extension] = batch["scope_extensions"]
        assert (extension["approver"], extension["approved_by"]) == (
            "policy",
            "policy:auto",
        )
        assert extension["dispatch_id"] == developer["dispatch_id"]
        if file_ledger:
            assert any(
                audit.get("decision") == "scope-extension"
                for audit in fixture._decision_audits(fixture.batch_id)
            )
        retry = fixture._auto_dispatch("developer")
        assert "harness/registry.py" in retry["write_paths"]
    finally:
        fixture.tearDown()
        fixture.doCleanups()


@pytest.mark.parametrize(
    "extended", [False, True], ids=["no-extension", "extend-scope"]
)
def test_a_manual_retry_names_requirements_only_once_the_scope_holds_the_extension(
    narrow_plan: coordinator_tests.CoordinatorRetryRoutingTests, extended: bool
) -> None:
    # Issue #1377 changes the automatic path only: a human retry of a blocked developer report
    # with a scope_extension stays unknown until `batch extend-scope` appends the paths.
    fixture = narrow_plan
    batch_id = fixture._create_batch()["batch_id"]
    fixture._accepted_architect(batch_id)
    developer = fixture._dispatch(batch_id, "developer")["brief"]
    fixture._start(developer["dispatch_id"])
    candidate, changed = fixture._developer_commit("x")
    fixture._submit(
        developer["dispatch_id"],
        fixture._developer_report(
            developer,
            candidate,
            changed,
            outcome="blocked",
            blockers={
                "status": "present",
                "details": "harness/registry.py is outside the scope",
            },
            checks_run=fixture._checks(developer, "not_run"),
            scope_extension=EXTENSION,
        ),
    )
    if extended:
        coordinator.extend_scope(fixture._args(batch=batch_id, **fixture._approval()))

    decided = fixture._decide(batch_id, "retry")

    routing = decided["dispatches"][-1]["decision"]["routing"]
    expected = ("requirements", "code_test") if extended else ("unknown", "unknown")
    assert (routing["reason_category"], routing["failure"]["domain"]) == expected
    assert decisions.spends_developer_budget(routing) is extended
