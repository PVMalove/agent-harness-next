"""QA runs the project command an acceptance criterion names; the developer does not (#1715)."""

from __future__ import annotations

import json
import os
from functools import partial
from unittest import mock

import pytest

from harness.orchestration import acceptance_commands, coordinator, verification_plan
from harness.orchestration.contract import ticket_diff_plan_commands
from harness.orchestration.core.report_evidence import deferred_environment_criteria
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.workflow import commit_plan
from tests.orchestration import runtime_store_support as support
from tests.orchestration import test_ci_collect as ci_collect
from tests.orchestration import test_integration_local_qa as local_qa_tests
from tests.orchestration import test_verification_plan_dispatch as plan_dispatch

DOD = ["The adapter is documented.", "`make verify` passes on Linux."]
PAIR = [{"dod_item": 2, "command": "make verify"}]
# One criterion with work for the developer and a command for QA, as in #1640.
MIXED = ["The adapter is documented and `make verify` passes."]
MIXED_PAIR = [{"dod_item": 1, "command": "make verify"}]


@pytest.mark.parametrize(
    ("text", "command"),
    [
        ("The docs are updated and make verify passes.", "make verify"),
        ("Run `make  verify`.", "make verify"),
        ("`dotnet test` is green", "dotnet test"),
        ("`dotnet test` /src stays unchanged", "dotnet test"),
        ("make verify - on every platform", "make verify"),
        ("`npm run build && npm test` passes", "npm run build && npm test"),
    ],
)
def test_a_criterion_that_names_the_project_command_is_paired(
    text: str, command: str
) -> None:
    assert acceptance_commands.find(["first", text], [command]) == [
        {"dod_item": 2, "command": command}
    ]


@pytest.mark.parametrize(
    ("text", "command"),
    [
        ("`dotnet test --filter Orders` passes", "dotnet test"),
        ("`npm test -- --ci` passes", "npm test"),
        ("`pytest tests/orders` passes", "pytest"),
        ("`pytest test_a.py::test_b` passes", "pytest"),
        ("`make verify FAST=1` passes", "make verify"),
        ("make verify-light passes", "make verify"),
        ("cmake verify passes", "make verify"),
        ("All tests are green.", "make verify"),
    ],
)
def test_a_narrower_or_other_command_is_not_paired(text: str, command: str) -> None:
    assert acceptance_commands.find([text], [command]) == []


def test_a_command_with_shell_syntax_keeps_its_exact_text() -> None:
    command = "npm run build && npm test"
    stage = verification_plan._acceptance_stage(
        command, 1, timeout_seconds=60, fingerprint="f"
    )
    plan: JsonObject = {
        "ticket_diff": {},
        "stages": [stage],
        "acceptance_commands": [command],
    }

    assert ticket_diff_plan_commands(plan) == [command]


def _name_criteria(
    fixture: plan_dispatch.TicketDiffFixture, definition_of_done: list[str]
) -> None:
    """Every batch the fixture creates carries ``definition_of_done``."""
    patcher = mock.patch.object(
        fixture.fx,
        "_create_batch",
        partial(fixture.fx._create_batch, definition_of_done=definition_of_done),
    )
    patcher.start()
    fixture.addCleanup(patcher.stop)


class _AcceptanceFixture(plan_dispatch.TicketDiffFixture):
    """A batch into ``integration/*`` whose criterion names the project gate."""

    definition_of_done = MIXED

    def setUp(self) -> None:
        super().setUp()
        _name_criteria(self, self.definition_of_done)


class AcceptanceCommandDispatchTests(_AcceptanceFixture):
    def test_only_the_qa_brief_runs_the_command_and_runs_it_last(self) -> None:
        self._configure(self._on())

        briefs = self._briefs("test_y", "z")

        self.assertEqual(
            briefs["qa"]["verification_commands"],
            ["make lint", "python -m pytest -q services/test_y.py", "make verify"],
        )
        for name in ("first", "retry", "clean_review"):
            with self.subTest(brief=name):
                self.assertEqual(briefs[name]["acceptance_commands"], MIXED_PAIR)
                self.assertNotIn("make verify", briefs[name]["verification_commands"])
        batch = self.fx._batch_record(briefs["batch_id"])
        self.assertEqual(batch["acceptance_commands"], MIXED_PAIR)
        self.assertEqual(batch["definition_of_done"], MIXED)

    def test_the_full_qa_plan_gets_no_second_run(self) -> None:
        self._configure(self._on(ticket_diff_selection=False))

        qa = self._briefs("test_y", "z")["qa"]

        self.assertEqual(qa["verification_commands"], ["make verify"])

    def test_a_config_edit_after_batch_create_does_not_drop_the_command(self) -> None:
        self._configure(self._on())
        batch_id, candidate = self._assessed_candidate_with_test()
        path = self.fx.repo / ".harness" / "orchestration.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        config["verification_commands"] = ["make other"]
        path.write_text(json.dumps(config), encoding="utf-8")

        self.assertEqual(
            acceptance_commands.commands(self.fx._batch_record(batch_id)),
            ["make verify"],
        )
        self.assertTrue(candidate)

    def test_a_qa_plan_without_the_stage_is_refused(self) -> None:
        with self.assertRaisesRegex(CoordinatorError, "no stage .* make verify"):
            verification_plan.require_covered(
                {
                    "ticket_diff": {"python_tests": [], "cargo_targets": []},
                    "stages": [],
                },
                ["make verify"],
            )

    def test_preflight_shows_the_pairs_before_the_batch_exists(self) -> None:
        self._configure(self._on())
        plan = {**self.fx._batch_plan(), "definition_of_done": DOD}

        shown = coordinator.preflight_batch(self.fx._args(**plan))
        without = coordinator.preflight_batch(
            self.fx._args(**{**plan, "definition_of_done": ["All tests are green."]})
        )

        self.assertEqual(shown["acceptance_commands"], PAIR)
        self.assertEqual(without["acceptance_commands"], [])


class PlainBatchTests(_AcceptanceFixture):
    definition_of_done = ["do the thing"]

    def test_a_batch_without_such_a_criterion_keeps_its_shape(self) -> None:
        self._configure(self._on())

        briefs = self._briefs("test_y", "z")

        self.assertNotIn(
            "acceptance_commands", self.fx._batch_record(briefs["batch_id"])
        )
        self.assertNotIn("acceptance_commands", briefs["qa"])
        self.assertNotIn("acceptance_commands", briefs["qa"]["verification_plan"])
        self.assertNotIn("make verify", briefs["qa"]["verification_commands"])


def _with_criterion(fixture: plan_dispatch.TicketDiffFixture, command: str) -> None:
    """Every batch of ``fixture`` names ``command``, which is also the project's gate."""
    _name_criteria(fixture, [f"`{command}` passes."])
    path = fixture.fx.repo / ".harness" / "orchestration.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["verification_commands"] = [command]
    path.write_text(json.dumps(config), encoding="utf-8")


class AcceptanceLocalQaTests(local_qa_tests.PlanLocalQaFixture):
    command = "echo full-gate"

    def _configure(self, *args: object, **kwargs: object) -> None:
        super()._configure(*args, **kwargs)  # type: ignore[arg-type]
        _with_criterion(self, self.command)

    def test_local_qa_of_the_pair_runs_the_command_too(self) -> None:
        result = self.local_qa()

        self.assertEqual(
            [(check["command"], check["result"]) for check in result["checks_run"]],
            [
                ("true", "pass"),
                ("echo pytest services/test_y.py", "pass"),
                (self.command, "pass"),
            ],
        )

    def test_the_runtime_confirms_the_run_with_the_command(self) -> None:
        support.runtime_binary()
        migrated = support.migrate(self.fx.repo)
        self.assertEqual(migrated.returncode, 0, migrated.stderr)
        runtime = support.ServingRuntime(self.fx.repo)
        self.addCleanup(runtime.stop)

        with mock.patch.dict(os.environ, support.cli_environ(runtime)):
            result = self.local_qa()

        self.assertEqual(result["checks_run"][-1]["command"], self.command)
        self.assertEqual(result["pair_verdict"]["verdict"], "ok")
        self.assertEqual(result["pair_verdict"]["violations"], [])


class AcceptanceLightCiTests(ci_collect._LightPair):
    def _configure(self, *args: object, **kwargs: object) -> None:
        super()._configure(*args, **kwargs)  # type: ignore[arg-type]
        _with_criterion(self, "make verify")

    def test_a_light_check_does_not_replace_the_command(self) -> None:
        result = self.collect()

        self.assertEqual(
            (result["outcome"], result["reason"]), ("fallback", "light_check")
        )
        self.assertTrue(result["local_qa_required"])


def _coverage(record: JsonObject) -> None:
    commit_plan._check_coverage(
        [{"dod_item": 1, "commits": ["a"]}, record],
        2,
        ["a"],
        lambda sha: sha,
        [("a", "step-1")],
        {"step-1": [1], "step-2": [2]},
        PAIR,
    )


def test_an_item_with_only_its_qa_command_left_is_not_open() -> None:
    record = {"dod_item": 2, "qa_command": "make verify"}

    _coverage(record)

    assert commit_plan.not_covered({"dod_coverage": [record]}) == []


def test_unfinished_work_of_such_an_item_stays_open() -> None:
    record = {"dod_item": 2, "not_covered": "the docs are missing"}

    _coverage(record)

    assert len(commit_plan.not_covered({"dod_coverage": [record]})) == 1


@pytest.mark.parametrize(
    "record",
    [
        {"dod_item": 2, "qa_command": "make lint"},
        {"dod_item": 1, "qa_command": "make verify"},
    ],
)
def test_a_qa_command_the_brief_does_not_assign_is_refused(record: JsonObject) -> None:
    with pytest.raises(CoordinatorError, match="do not assign"):
        commit_plan._check_coverage(
            [record],
            2,
            ["a"],
            lambda sha: sha,
            [("a", "step-1")],
            {"step-1": [1]},
            PAIR,
        )


def test_review_defers_only_the_criteria_qa_does_not_run() -> None:
    rows = [
        {"criterion": text, "status": "unverified", "unverified_reason": "environment"}
        for text in DOD
    ]
    report: JsonObject = {"review": {"spec": {"criteria": rows}}}

    deferred = deferred_environment_criteria(
        report, {"definition_of_done": DOD, "acceptance_commands": PAIR}
    )

    assert [row["criterion"] for row in deferred] == [DOD[0]]
    assert len(deferred_environment_criteria(report, {"definition_of_done": DOD})) == 2
