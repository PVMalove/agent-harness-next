"""``batch create`` freezes ``quality_metrics.mutation`` in the batch and its plan (ADR 0054, 5)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from harness.health.mutation_policy import DEFAULTS
from harness.orchestration import coordinator, mutation_phase, operational_guards
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.ledger import ledger_ops
from harness.orchestration.mutation import registry
from harness.orchestration.workflow import history
from tests.orchestration._coordinator_harness import CoordinatorRetryRoutingBase

FIELDS = ("mutation_policy", "mutation_policy_sha256")


class Fixture(CoordinatorRetryRoutingBase):
    """The shared coordinator repository with an editable ``project.json``."""

    file_ledger = True

    def runTest(self) -> None:
        """Lets the fixture be built without a test method."""

    def project(self, mutation: JsonObject | None, **extra: object) -> None:
        value: JsonObject = {"qa_gate_commands": ["true"], **extra}
        if mutation is not None:
            value["quality_metrics"] = {"mutation": mutation}
        (self.repo / ".harness/project.json").write_text(json.dumps(value), encoding="utf-8")

    def orchestration(self, value: JsonObject) -> None:
        (self.repo / ".harness/orchestration.json").write_text(
            json.dumps(value), encoding="utf-8"
        )

    def plan_record(self, batch_id: str) -> JsonObject:
        return coordinator._read_object(self._records() / "plans" / f"{batch_id}.json", "plan")


@pytest.fixture
def fixture() -> Iterator[Fixture]:
    value = Fixture()
    value.setUp()
    try:
        yield value
    finally:
        value.tearDown()


def test_a_later_project_edit_leaves_the_frozen_policy_of_the_batch(fixture: Fixture) -> None:
    fixture.project({"mode": "advisory", "min_score": 0.4})

    batch = fixture._create_batch()
    fixture.project({"mode": "blocking", "min_score": 1})

    expected = {**DEFAULTS, "mode": "advisory", "min_score": 0.4}
    digest = operational_guards.policy_digest(expected)
    for record in (
        fixture._batch_record(batch["batch_id"]),
        fixture.plan_record(batch["batch_id"]),
    ):
        assert record["mutation_policy"] == expected
        assert record["mutation_policy_sha256"] == digest


@pytest.mark.parametrize("mutation", [None, {}, {"mode": "off", "min_score": 0.1}])
def test_a_batch_without_the_phase_keeps_its_record_shape(
    fixture: Fixture, mutation: JsonObject | None
) -> None:
    fixture.project(mutation)

    batch = fixture._create_batch()

    for record in (batch, fixture.plan_record(batch["batch_id"])):
        assert not set(FIELDS) & set(record)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"mutation_policy": {"mode": "off"}}, "does not match its immutable plan"),
        ({"mutation_policy_sha256": "0" * 64}, "does not match its immutable plan"),
        ({"mutation_policy": None, "mutation_policy_sha256": None}, "is incomplete"),
    ],
)
def test_a_batch_whose_policy_left_its_plan_is_refused(
    fixture: Fixture, change: JsonObject, message: str
) -> None:
    fixture.project({"mode": "blocking"})
    record = fixture._create_batch()
    record = fixture._batch_record(record["batch_id"])
    for field, value in change.items():
        if value is None:
            del record[field]
        else:
            record[field] = value
    root = ledger_ops._state_root(fixture._args(), fixture.repo)

    with pytest.raises(CoordinatorError, match=message):
        history._validate_batch_integrity(root, record)


@pytest.mark.parametrize(
    ("mutation", "orchestration", "named"),
    [
        ({"mode": "advisory", "min_score": 2}, {}, "min_score"),
        (
            {"mode": "advisory"},
            {"operations": {"mutation_qa": {"worker_image": "mutation:local"}}},
            "operations.mutation_qa.worker_image",
        ),
        (
            {"mode": "advisory"},
            {"operations": {"mutation_qa": {"resources": {"cpus": 2}}}},
            "operations.mutation_qa.resources",
        ),
        (
            {"mode": "advisory"},
            {
                "access_policy": {
                    "operations": {
                        "qa": {
                            "mode": "sandbox",
                            "container": {
                                "worker_image": "qa:local",
                                "proxy_image": "proxy:local",
                            },
                        }
                    }
                },
                "extensions": {"runtime_access": "docker"},
            },
            "access_policy.operations.qa",
        ),
    ],
)
def test_a_policy_the_phase_cannot_honour_creates_no_batch(
    fixture: Fixture, mutation: JsonObject, orchestration: JsonObject, named: str
) -> None:
    fixture.project(mutation)
    if orchestration:
        fixture.orchestration(orchestration)

    with pytest.raises(CoordinatorError) as caught:
        fixture._create_batch()

    assert named in caught.value.message
    assert caught.value.remedy
    assert not list((fixture._records() / "batches").glob("batch-*.json"))


def test_mutmut_on_windows_creates_no_batch(
    fixture: Fixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(registry, "sys", SimpleNamespace(platform="win32"))
    fixture.project({"mode": "advisory", "tools": {"python": "mutmut"}})

    with pytest.raises(CoordinatorError, match="tools.python: mutmut .*Windows") as caught:
        fixture._create_batch()

    assert "cosmic-ray" in caught.value.remedy
    assert not list((fixture._records() / "batches").glob("batch-*.json"))


def test_the_core_policy_of_a_full_frozen_policy_keeps_every_limit() -> None:
    frozen = {**DEFAULTS, "mode": "blocking", "tool_args": {"python": []}, "baseline_runs": 3}

    policy = mutation_phase.core_policy(frozen)

    assert (policy.mode, policy.baseline_runs, policy.max_mutants) == ("blocking", 3, 60)
