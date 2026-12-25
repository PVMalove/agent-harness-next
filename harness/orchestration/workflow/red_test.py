"""The red test of a diagnostician report (ADR 0052, section 2; issue #1538).

A diagnostician reports ``red_test`` (the reproducing test) and ``root_cause``. ``report submit``
checks their shape and that the reported commit adds only test files (``validate_report``); the
coordinator then runs the test in a clean-room checkout of that commit with ``batch red-test``
(``run_red_test``) and records the result. Production code on the commit equals the batch base, so
only a failing test (``red``) proves that the test reproduces the bug; ``batch decide`` accepts the
report only with that record (``require_red``).
"""

from __future__ import annotations

import argparse
import re
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from harness.health.isolated_runner import command_for, valid_test_id
from harness.orchestration.core import config as core_config
from harness.orchestration.core import utils
from harness.orchestration.core.constants import (
    RED_TEST_FIELDS,
    ROOT_CAUSE_FIELDS,
    ROOT_CAUSE_SOURCES,
    BugfixStage,
)
from harness.orchestration.core.git_utils import (
    _changed_files_between,
    _git_is_ancestor,
)
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _non_empty,
    _repo,
)
from harness.orchestration.ledger.ledger_ops import (
    _ledger_lock,
    _load_batch,
    _load_dispatch,
    _replace_record,
    _state_root,
)
from harness.orchestration.ledger.lifecycle import BatchRecord, LifecycleLedger

if TYPE_CHECKING:
    from harness.gate_runner.gate_runner import GateResult

ROLE = "diagnostician"
DECISION = "red-test"
RECORDS_FIELD = "red_test_checks"
REPORT_FIELDS = ("red_test", "root_cause")
# The exit code of a test runner whose test ran and failed; every other non-zero code means the
# test could not run (a collection error, a usage error, no test selected).
RED_EXIT_CODE = 1
EVIDENCE_LIMIT = 2000
_EXIT = re.compile(r"^exit (-?\d+);")
_PASSED = re.compile(r"\b\d+ passed\b")
NO_TEST_RAN = "no test passed: the red test was skipped, deselected or not collected"
RED_REMEDY = "run `batch red-test --batch <batch>` on the pending diagnostician report, or decide retry"


def _refuse(message: str, remedy: str) -> CoordinatorError:
    return CoordinatorError(f"completion report {message}", remedy=remedy)


def validate_report(
    report: JsonObject, dispatch: JsonObject, repo: Path | None
) -> None:
    """Check the diagnostician fields of ``report`` at ``report submit``.

    Only a diagnostician report carries ``red_test`` and ``root_cause``; a completed one carries
    both. The test lies in the project's test paths (the diagnostician's ``write_paths``), and
    the reported commit descends from ``snapshot_commit`` and changes only test paths."""
    present = [field for field in REPORT_FIELDS if field in report]
    if dispatch.get("role") != ROLE:
        if present:
            raise _refuse(
                f"fields {present} belong only to a diagnostician report",
                f"drop {', '.join(present)} from the completion report",
            )
        return
    if report.get("outcome") != "completed" and not present:
        return
    missing = [field for field in REPORT_FIELDS if field not in report]
    if missing:
        raise _refuse(
            f"of a diagnostician lacks {missing}",
            "report red_test {path, test_id} and root_cause {source, statement, node}",
        )
    test_paths = [str(path) for path in dispatch.get("write_paths", [])]
    red_test = report["red_test"]
    if not isinstance(red_test, dict) or set(red_test) != RED_TEST_FIELDS:
        raise _refuse(
            'red_test must be {"path": ..., "test_id": ...}',
            "report red_test as an object with exactly path and test_id",
        )
    path, test_id = red_test["path"], red_test["test_id"]
    # fnmatchcase lets "tests/../src/x.py" match "tests/**"; only a normalized relative path counts.
    if (
        not isinstance(path, str)
        or path != PurePosixPath(path).as_posix()
        or "\\" in path
        or path.startswith("/")
        or ".." in PurePosixPath(path).parts
        or not any(fnmatchcase(path, pattern) for pattern in test_paths)
    ):
        raise _refuse(
            f"red_test.path {path!r} lies outside the project test paths {test_paths}",
            "commit the reproducing test inside the project's test_paths and report its path",
        )
    # A bare prefix lets "tests/x.py/../../src/y.py::t" address a file outside red_test.path.
    if not valid_test_id(test_id) or (
        test_id != path and not str(test_id).startswith(f"{path}::")
    ):
        raise _refuse(
            f"red_test.test_id {test_id!r} is not a test id of {path!r}",
            "report red_test.path itself or red_test.path followed by '::' and the test node",
        )
    cause = report["root_cause"]
    if (
        not isinstance(cause, dict)
        or set(cause) != ROOT_CAUSE_FIELDS
        or cause["source"] not in ROOT_CAUSE_SOURCES
        or not _non_empty(cause["statement"])
        or not (cause["node"] is None or isinstance(cause["node"], str))
    ):
        raise _refuse(
            'root_cause must be {"source": "ticket-rca" | "diagnosed", "statement": '
            '<text>, "node": <node> | null}',
            "report root_cause with exactly source, statement and node",
        )
    if repo is None:
        return
    snapshot = str(dispatch.get("snapshot_commit"))
    commit = str(report.get("commit_sha"))
    if not _git_is_ancestor(repo, snapshot, commit):
        raise _refuse(
            f"commit_sha {commit} does not descend from snapshot_commit {snapshot}",
            "commit the reproducing test on top of the dispatch snapshot_commit",
        )
    outside = [
        changed
        for changed in _changed_files_between(repo, snapshot, commit)
        if not any(fnmatchcase(changed, pattern) for pattern in test_paths)
    ]
    if outside:
        raise _refuse(
            f"commit changes files outside the project test paths: {', '.join(outside)}",
            "commit only the reproducing test: production code on the commit must equal the base",
        )


def records(batch: JsonObject) -> list[JsonObject]:
    """The ``batch red-test`` records of ``batch``, oldest first."""
    value = batch.get(RECORDS_FIELD)
    return (
        [item for item in value if isinstance(item, dict)]
        if isinstance(value, list)
        else []
    )


def check_for(batch: JsonObject, report_sha256: object) -> JsonObject | None:
    """The newest red-test record of the report with ``report_sha256``, or ``None``."""
    for record in reversed(records(batch)):
        if record.get("report_sha256") == report_sha256:
            return record
    return None


def require_red(batch: JsonObject, entry: JsonObject) -> JsonObject:
    """The ``red`` record of the pending diagnostician ``entry``; refuse its accept without one."""
    record = check_for(batch, entry.get("report_sha256"))
    if record is None or record.get("result") != "red":
        found = (
            "no red-test record"
            if record is None
            else f"red_test is {record['result']}"
        )
        raise CoordinatorError(
            f"a diagnostician report is accepted only after its red_test fails on the base "
            f"({found})",
            remedy=RED_REMEDY,
        )
    return record


def classify(exit_code: int | None) -> str:
    """``red`` for a failed test, ``green`` for a passing one, ``not-runnable`` otherwise."""
    if exit_code == 0:
        return "green"
    if exit_code == RED_EXIT_CODE:
        return "red"
    return "not-runnable"


def _pending(
    root: Path, batch: JsonObject
) -> tuple[JsonObject, JsonObject, JsonObject]:
    from harness.orchestration.ledger.recovery_chain import active_dispatches
    from harness.orchestration.workflow.history import _pending_report

    pending = [
        item
        for item in active_dispatches(batch)
        if item.get("state") == "reported" and "decision" not in item
    ]
    if len(pending) != 1 or pending[0].get("role") != ROLE:
        raise CoordinatorError(
            "batch has no diagnostician report awaiting a decision",
            remedy="run batch red-test after a diagnostician report is submitted and before "
            "its decision",
        )
    report = _pending_report(root, batch, pending[0])
    if report.get("outcome") != "completed" or "red_test" not in report:
        raise CoordinatorError(
            "the pending diagnostician report has no red_test to run",
            remedy="decide retry or block for a diagnostician report that is not completed",
        )
    return pending[0], report, _load_dispatch(root, pending[0]["dispatch_id"])


def _runner(repo: Path, dispatch: JsonObject) -> list[str]:
    pinned = (
        dispatch.get("orchestration_policy", {}).get("configuration", {}).get("project")
    )
    project = pinned if isinstance(pinned, dict) else core_config._project(repo)
    runner = project.get("test_runner")
    command = runner.get("command") if isinstance(runner, dict) else None
    if not isinstance(command, list) or not all(
        isinstance(part, str) for part in command
    ):
        raise CoordinatorError(
            "the project has no test_runner command to run the red test",
            remedy="declare test_runner.command in .harness/project.json",
        )
    return [str(part) for part in command]


def _run(repo: Path, commit: str, argv: list[str]) -> tuple[str, int | None, str]:
    """Run ``argv`` once in a clean-room checkout of ``commit``: (result, exit code, evidence)."""
    from harness.gate_runner.gate_runner import (
        CleanRoomPolicy,
        GateRunnerError,
        run_gate,
    )

    try:
        gate = run_gate([argv], CleanRoomPolicy(repo, commit), stop_on_failure=True)
    except GateRunnerError as exc:
        return "unavailable", None, str(exc)[:EVIDENCE_LIMIT]
    evidence = gate.checks[0]["evidence"] if gate.checks else ""
    found = _EXIT.match(evidence)
    exit_code = int(found.group(1)) if found else None
    result = classify(exit_code)
    if result == "green" and not _ran_a_test(gate):
        # A skipped or deselected test exits 0 too, yet it proves nothing about the bug (#1576).
        result = "not-runnable"
        evidence = f"{evidence} | {NO_TEST_RAN}"
    return result, exit_code, evidence[:EVIDENCE_LIMIT]


def _ran_a_test(gate: GateResult) -> bool:
    """Whether the runner's own output reports at least one passed test."""
    files = gate.evidence.files if gate.evidence is not None else {}
    return any(
        _PASSED.search(text)
        for name, text in files.items()
        if name.endswith(".stdout.txt")
    )


def run_red_test(args: argparse.Namespace) -> JsonObject:
    """``batch red-test``: run the red test of the pending diagnostician report and record it.

    The test runs outside the ledger lock; the record is written only if the same report still
    waits for its decision. A ``red`` result moves the bugfix stage to ``confirm-cause``."""
    repo = _repo(args)
    root = _state_root(args, repo)
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        batch = _load_batch(root, args.batch)
        entry, report, dispatch = _pending(root, batch)
    test_id = str(report["red_test"]["test_id"])
    commit = str(report["commit_sha"])
    result, exit_code, evidence = _run(
        repo, commit, command_for(_runner(repo, dispatch), test_id)
    )
    record: JsonObject = {
        "dispatch_id": entry["dispatch_id"],
        "report_sha256": entry["report_sha256"],
        "commit_sha": commit,
        "base_commit": dispatch.get("snapshot_commit"),
        "test_id": test_id,
        "result": result,
        "exit_code": exit_code,
        "checked_at": utils._now(),
        "evidence": evidence,
    }
    with _ledger_lock(ledger):
        batch = _load_batch(root, args.batch)
        current, _, _ = _pending(root, batch)
        if current.get("report_sha256") != entry["report_sha256"]:
            raise CoordinatorError(
                "the pending diagnostician report changed while its red test ran",
                remedy="run batch red-test again",
            )
        batch[RECORDS_FIELD] = [*records(batch), record]
        _replace_record(
            ledger,
            BatchRecord.from_dict(batch),
            decision={"decision": DECISION, "red_test": record},
        )
        if result == "red" and batch.get("bugfix_stage") == BugfixStage.DIAGNOSE.value:
            from harness.orchestration.workflow.bugfix import move_stage_locked

            move_stage_locked(
                ledger,
                batch,
                BugfixStage.CONFIRM_CAUSE.value,
                approver=None,
                reason=None,
            )
    return record
