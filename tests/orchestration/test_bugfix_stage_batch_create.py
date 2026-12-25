"""``batch create --kind bugfix`` (ADR 0052, sections 1 and 5): the batch records its kind, its
``bugfix`` object and the stage ``diagnose``, the plan freezes the kind and the object, Python
refuses until the runtime confirms the store schema version 9, and a rewind leaves an audit
event."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import cast
from unittest import mock

from harness.orchestration import coordinator
from harness.orchestration.core.constants import BUGFIX_STORE_FEATURE, PLAN_FIELDS
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.runtime_client import RuntimeClientError
from harness.orchestration.workflow import batch_progress, bugfix

from ._coordinator_harness import CoordinatorLedgerMigrationBase, _git, _ns

TARGET = "integration/epic-x"
SERVES = "harness.orchestration.workflow.bugfix.runtime_serves_bugfix"


class BugfixBatchCreateTests(CoordinatorLedgerMigrationBase):
    def setUp(self) -> None:
        super().setUp()
        _git(self.repo, "push", "origin", f"master:{TARGET}")

    def _args(self, **overrides: object) -> argparse.Namespace:
        worktree = self.tmp / "worktree"
        if not worktree.exists():
            _git(
                self.repo,
                "worktree",
                "add",
                "-b",
                "feature/issue-7-fix",
                str(worktree),
                "master",
            )
        values: dict[str, object] = {
            "repo": str(self.repo),
            "state_dir": str(self.state_dir),
            "ticket": "#7",
            "goal": None,
            "branch": "feature/issue-7-fix",
            "worktree": str(worktree),
            "allowed_path": ["**"],
            "integration_ref": None,
            "definition_of_done": ["fix the bug"],
            "prohibited_change": ["secrets"],
            "required_gate": None,
            "dependency": None,
            "expected_file": ["services/x.py"],
            "expected_service": ["core"],
            "expected_changed_lines": 10,
            "expected_context_tokens": None,
            "kind": "bugfix",
            "target": TARGET,
            "qa_scope": "full",
        }
        values.update(overrides)
        return _ns(**values)

    def _record(self, directory: str, batch_id: str) -> JsonObject:
        path = self._records_root() / directory / f"{batch_id}.json"
        return cast(JsonObject, json.loads(path.read_text(encoding="utf-8")))

    def _batches(self) -> list[Path]:
        return sorted((self._records_root() / "batches").glob("*.json"))

    def test_a_bugfix_batch_records_its_kind_object_and_first_stage_in_batch_and_plan(
        self,
    ) -> None:
        with mock.patch(SERVES, return_value=True):
            created = coordinator.create_batch(self._args())

        batch = self._record("batches", cast(str, created["batch_id"]))
        plan = self._record("plans", cast(str, created["batch_id"]))
        assert batch["kind"] == "bugfix"
        assert batch["bugfix"] == {"qa_scope": "full", "target": TARGET}
        assert batch["bugfix_stage"] == "diagnose"
        assert batch["integration_ref"] == TARGET
        assert plan["kind"] == "bugfix"
        assert plan["bugfix"] == batch["bugfix"]
        assert "bugfix_stage" not in plan
        assert batch_progress.batch_progress(batch)["bugfix_stage"] == "diagnose"

    def test_the_qa_scope_defaults_to_ticket_impact(self) -> None:
        with mock.patch(SERVES, return_value=True):
            created = coordinator.create_batch(self._args(qa_scope=None))

        batch = self._record("batches", cast(str, created["batch_id"]))
        assert batch["bugfix"] == {"qa_scope": "ticket-impact", "target": TARGET}

    def test_python_refuses_a_bugfix_batch_until_the_runtime_confirms_the_store(
        self,
    ) -> None:
        before = self._batches()
        with mock.patch(SERVES, return_value=False):
            with self.assertRaises(CoordinatorError) as refused:
                coordinator.create_batch(self._args())

        assert "harness-runtime" in refused.exception.remedy
        assert self._batches() == before

    def test_bugfix_flags_without_the_kind_or_a_bad_target_are_refused(self) -> None:
        before = self._batches()
        overrides_list: list[dict[str, object]] = [
            {"kind": None, "qa_scope": None},
            {"kind": None, "target": None},
            {"target": None},
            {"target": "main"},
            {"target": "integration/"},
            {"integration_ref": "master"},
        ]
        for overrides in overrides_list:
            with mock.patch(SERVES, return_value=True):
                with self.assertRaises(CoordinatorError, msg=str(overrides)):
                    coordinator.create_batch(self._args(**overrides))
        assert self._batches() == before

    def test_a_batch_without_the_kind_keeps_its_fields(self) -> None:
        with mock.patch(SERVES, side_effect=AssertionError("no probe")):
            created = coordinator.create_batch(
                self._args(
                    kind=None, target=None, qa_scope=None, integration_ref="master"
                )
            )

        batch = self._record("batches", cast(str, created["batch_id"]))
        plan = self._record("plans", cast(str, created["batch_id"]))
        for absent in ("kind", "bugfix", "bugfix_stage"):
            assert absent not in batch
            assert absent not in plan
        assert set(plan) == {*PLAN_FIELDS, "goal"}
        assert "kind" not in batch_progress.batch_progress(batch)

    def test_a_stage_moves_forward_and_a_rewind_writes_its_audit_event(self) -> None:
        with mock.patch(SERVES, return_value=True):
            created = coordinator.create_batch(self._args())
        batch_id = cast(str, created["batch_id"])
        root = self.state_dir.resolve()

        bugfix.move_bugfix_stage(
            root, batch_id, "confirm-cause", approver=None, reason=None
        )
        with self.assertRaises(CoordinatorError):
            bugfix.move_bugfix_stage(
                root, batch_id, "code-review", approver=None, reason=None
            )
        with self.assertRaises(CoordinatorError):
            bugfix.move_bugfix_stage(
                root, batch_id, "diagnose", approver=None, reason=None
            )
        bugfix.move_bugfix_stage(
            root,
            batch_id,
            "diagnose",
            approver={
                "approved_by": "operator",
                "approved_at": "2026-12-18T00:00:00+00:00",
            },
            reason="the confirmed cause was wrong",
        )

        assert self._record("batches", batch_id)["bugfix_stage"] == "diagnose"
        audits = [
            record["details"]["decision"]
            for record in (
                json.loads(path.read_text(encoding="utf-8"))
                for path in (self._records_root() / "audit").glob("*.json")
            )
            if record["action"] == "transition"
            and record["details"].get("path") == f"batches/{batch_id}.json"
            and isinstance(record["details"].get("decision"), dict)
            and "bugfix_stage" in record["details"]["decision"]
        ]
        moves = sorted(entry["bugfix_stage"]["move"] for entry in audits)
        assert moves == ["advance", "rewind"]
        rewind = next(e for e in audits if e["bugfix_stage"]["move"] == "rewind")
        assert rewind == {
            "decision": "bugfix-stage",
            "bugfix_stage": {
                "approved_at": "2026-12-18T00:00:00+00:00",
                "approved_by": "operator",
                "from_stage": "confirm-cause",
                "move": "rewind",
                "reason": "the confirmed cause was wrong",
                "to_stage": "diagnose",
            },
        }


def test_the_runtime_serves_bugfix_only_when_its_hello_lists_the_capability(
    tmp_path: Path,
) -> None:
    assert bugfix.runtime_serves_bugfix(tmp_path) is False
    reply = mock.Mock(hello={"features": ["state.read", BUGFIX_STORE_FEATURE]})
    client = mock.Mock()
    client.paths.token.is_file.return_value = True
    client.call.return_value = reply
    with mock.patch.object(bugfix, "RuntimeClient", return_value=client):
        assert bugfix.runtime_serves_bugfix(tmp_path) is True
        reply.hello = {"features": ["state.read"]}
        assert bugfix.runtime_serves_bugfix(tmp_path) is False
        client.call.side_effect = RuntimeClientError(
            "unavailable", "down", remedy="start it", domain="transport"
        )
        assert bugfix.runtime_serves_bugfix(tmp_path) is False


def test_batch_create_parses_the_bugfix_flags_and_leaves_them_unset_without_them() -> (
    None
):
    required = [
        "batch",
        "create",
        "--ticket",
        "#7",
        "--branch",
        "b",
        "--worktree",
        "w",
        "--definition-of-done",
        "d",
        "--prohibited-change",
        "p",
    ]

    parsed = coordinator.parser().parse_args(
        [*required, "--kind", "bugfix", "--target", TARGET, "--qa-scope", "full"]
    )
    plain = coordinator.parser().parse_args(required)

    assert (parsed.kind, parsed.target, parsed.qa_scope) == ("bugfix", TARGET, "full")
    assert (plain.kind, plain.target, plain.qa_scope) == (None, None, None)
