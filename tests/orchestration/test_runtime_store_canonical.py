"""The canonical JSON of the runtime store equals the canonical JSON of the file ledger.

``crates/state/tests/fixtures/canonical_golden.expected`` holds the bytes Python writes for
``canonical_golden.json``. This module proves that Python still writes exactly those bytes, and the
Rust test ``canonical::tests::the_golden_fixture_is_written_byte_for_byte_as_python_writes_it``
proves that the Rust writer does. Both languages therefore agree on every ``record_sha256``,
``brief_sha256`` and ``report_sha256`` that hashes a canonical form (ADR 0020, section 4).
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

from harness.orchestration import contract, operational_guards
from harness.orchestration.core import constants, scope
from harness.orchestration.core.constants import BatchState, DispatchState
from harness.orchestration.core.system_fields import load_registry
from harness.orchestration.ledger.lifecycle import _canonical
from harness.orchestration.workflow import approval, recovery_events, startup

ROOT = Path(__file__).resolve().parents[2]
STATE_CRATE = ROOT / "native/harness-runtime/crates/state"
FIXTURES = STATE_CRATE / "tests/fixtures"


def test_python_writes_the_golden_bytes() -> None:
    source = (FIXTURES / "canonical_golden.json").read_text(encoding="utf-8")

    written = _canonical(json.loads(source))

    assert (
        written.encode("utf-8") == (FIXTURES / "canonical_golden.expected").read_bytes()
    )


def test_the_golden_fixture_covers_the_cases_the_two_writers_could_differ_on() -> None:
    source = (FIXTURES / "canonical_golden.json").read_text(encoding="utf-8")
    expected = (FIXTURES / "canonical_golden.expected").read_text(encoding="utf-8")

    for needle in (
        "1e-05",
        "1e+16",
        "123456789012345678901234567890",
        "-0.0",
        "😀",
        "\\u0000",
    ):
        assert needle in expected
    assert "\x7f" in expected
    assert '"keys \\"quoted\\"\\n"' in expected
    assert "1E-5" in source


def _digest_cases() -> list[dict[str, object]]:
    golden = json.loads((FIXTURES / "digest_golden.json").read_text(encoding="utf-8"))
    cases: list[dict[str, object]] = golden["cases"]
    return cases


def test_python_digests_equal_the_shared_golden_vectors() -> None:
    """``state::canonical`` hashes approval facts in the compact form of
    ``operational_guards._digest`` and sorts escalations by the default ``json.dumps`` text; the
    Rust test ``crates/state/tests/digest_golden.rs`` checks the same vectors."""
    for case in _digest_cases():
        value = case["value"]

        compact = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        assert compact == case["compact"], case["name"]
        assert operational_guards._digest(value) == case["compact_sha256"], case["name"]
        assert json.dumps(value, sort_keys=True) == case["sort_key"], case["name"]


def test_the_digest_vectors_cover_the_cases_the_two_writers_could_differ_on() -> None:
    sort_keys = "".join(str(case["sort_key"]) for case in _digest_cases())
    compact = "".join(str(case["compact"]) for case in _digest_cases())

    for needle in ("\\ud83d\\ude00", "\\u00e9", "\\u007f", '\\"', "\\\\"):
        assert needle in sort_keys
    for needle in ("😀", "é", "\x7f", '\\"', "\\\\"):
        assert needle in compact


def test_the_rust_state_vocabularies_equal_the_python_vocabularies() -> None:
    """The store validates batch and dispatch states against lists of its own."""
    rust = (STATE_CRATE / "src/vocabulary.rs").read_text(encoding="utf-8")

    for name, vocabulary in (
        ("BATCH_STATES", BatchState),
        ("DISPATCH_STATES", DispatchState),
    ):
        block = rust.split(f"pub const {name}")[1].split("];")[0]
        listed = [part.split('"')[1] for part in block.split(",") if '"' in part]
        assert listed == [state.value for state in vocabulary], name


def _rust_list(name: str) -> list[str]:
    rust = (STATE_CRATE / "src/vocabulary.rs").read_text(encoding="utf-8")
    block = rust.split(f"pub const {name}:")[1].split("];")[0]
    block = re.split(r"=\s*\[", block, maxsplit=1)[1]
    return [part.split('"')[1] for part in block.split(",") if '"' in part]


def _rust_names() -> list[str]:
    rust = (STATE_CRATE / "src/vocabulary.rs").read_text(encoding="utf-8")
    return re.findall(r"^pub const (\w+):", rust, flags=re.MULTILINE)


def _preserved_progress_fields() -> set[str]:
    """The key set ``preserved_progress.validate_event`` compares the evidence with: the one set
    literal of strings in that function that names ``source_dispatch_id``."""
    source = (ROOT / "harness/orchestration/workflow/preserved_progress.py").read_text(
        encoding="utf-8"
    )
    function = next(
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef) and node.name == "validate_event"
    )
    literals: list[set[str]] = []
    for node in ast.walk(function):
        if not isinstance(node, ast.Set):
            continue
        strings = {
            element.value
            for element in node.elts
            if isinstance(element, ast.Constant) and isinstance(element.value, str)
        }
        if len(strings) == len(node.elts):
            literals.append(strings)
    found = [literal for literal in literals if "source_dispatch_id" in literal]
    assert len(found) == 1, found
    return found[0]


def test_the_rust_closed_batch_lists_equal_their_python_sources() -> None:
    """The store and the coordinator guard invariant I2 (ADR 0048) with the same two sets."""
    assert set(_rust_list("OPEN_DISPATCH_STATUSES")) == {
        str(state) for state in constants.OPEN_DISPATCH_STATUSES
    }
    assert set(_rust_list("CLOSED_BATCH_STATES")) == {
        str(state) for state in constants.TERMINAL_BATCH_STATES
    }


def test_the_rust_deletable_batch_states_equal_their_python_source() -> None:
    """Only a completed, not-required or abandoned batch is marked for deletion (ADR 0048)."""
    assert set(_rust_list("DELETABLE_BATCH_STATES")) == {
        str(state) for state in constants.DELETABLE_BATCH_STATES
    }
    assert set(_rust_list("DELETABLE_BATCH_STATES")) == {
        "completed",
        "not-required",
        "abandoned",
    }
    assert "deleting" in _rust_list("CLOSED_BATCH_STATES")


def test_the_rust_batch_contract_lists_equal_their_python_sources() -> None:
    """``policy.rs`` checks a batch against lists of its own: a list that drifts from the one
    ``history._validate_batch_integrity`` uses makes the two validators disagree."""
    ordered: dict[str, Iterable[object]] = {
        "RECOVERY_ROUTES": constants.RECOVERY_ROUTES,
        "RETRY_REASONS": tuple(constants.RetryReason),
        "CONTEXT_TELEMETRY_SOURCES": constants.CONTEXT_TELEMETRY_SOURCES,
        "ATTENTION_REASONS": operational_guards.ATTENTION_REASONS,
        "ATTENTION_STATE_FIELDS": constants.ATTENTION_STATE_FIELDS,
        "AUTO_DECISION_KINDS": constants.AUTO_DECISION_KINDS,
        "AUTO_STOP_BUDGET_EXHAUSTED": constants.AUTO_STOP_REASONS["budget-exhausted"],
        "AUTO_STOP_INTEGRITY_FAILURE": constants.AUTO_STOP_REASONS["integrity-failure"],
        "AUTO_STOP_NO_AUTOMATIC_ROUTE": constants.AUTO_STOP_REASONS[
            "no-automatic-route"
        ],
        "PLAN_FIELDS": constants.PLAN_FIELDS,
        "BATCH_WRITER_ROLES": constants.BATCH_WRITER_ROLES,
        "PIPELINE_ROLES": load_registry().fields["pipeline.role"].allowed,
        "REQUIRED_GATES": constants.REQUIRED_GATES,
        "CARRIED_ITEM_SOURCES": constants.CARRIED_ITEM_SOURCES,
        "BATCH_KINDS": constants.BATCH_KINDS,
        "BUGFIX_STAGES": tuple(constants.BugfixStage),
        "BUGFIX_REWIND_STAGES": constants.BUGFIX_REWIND_STAGES,
        "BUGFIX_QA_SCOPES": constants.BUGFIX_QA_SCOPES,
        "BUGFIX_TARGET_PREFIXES": constants.BUGFIX_TARGET_PREFIXES,
        "BUGFIX_STAGE_MOVES": constants.BUGFIX_STAGE_MOVES,
    }
    for name, source in ordered.items():
        assert _rust_list(name) == [str(item) for item in source], name
    sets: dict[str, Iterable[str]] = {
        "CONTEXT_PRESSURE_FIELDS": constants.CONTEXT_PRESSURE_FIELDS,
        "CARRIED_ITEM_RECORD_FIELDS": constants.CARRIED_ITEM_RECORD_FIELDS,
        "ATTENTION_EVENT_KINDS": constants.ATTENTION_EVENT_KINDS,
        "AUTO_DECISION_FIELDS": constants.AUTO_DECISION_FIELDS,
        "AUTO_EVIDENCE_BATCH_APPROVE": constants.AUTO_EVIDENCE_FIELDS["batch-approve"],
        "AUTO_EVIDENCE_DISPATCH": constants.AUTO_EVIDENCE_FIELDS["dispatch"],
        "AUTO_EVIDENCE_CONTINUATION": constants.AUTO_EVIDENCE_FIELDS["continuation"],
        "AUTO_EVIDENCE_DECISION": constants.AUTO_EVIDENCE_FIELDS["decision"],
        "AUTO_EVIDENCE_CARRY_OVER": constants.AUTO_EVIDENCE_FIELDS["carry-over"],
        "AUTO_STOP_FIELDS": constants.AUTO_STOP_FIELDS,
        "AUTO_REPORT_FIELDS": constants.AUTO_REPORT_FIELDS,
        "RECOVERY_EVENT_FIELDS": recovery_events.EVENT_FIELDS,
        "STARTUP_EVIDENCE_FIELDS": startup.FIELDS,
        "EXTENSION_FIELDS": scope.EXTENSION_FIELDS,
        "PRESERVED_PROGRESS_FIELDS": _preserved_progress_fields(),
        "BUGFIX_FIELDS": constants.BUGFIX_FIELDS,
        "BUGFIX_ADVANCE_FIELDS": constants.BUGFIX_ADVANCE_FIELDS,
        "BUGFIX_REWIND_FIELDS": constants.BUGFIX_REWIND_FIELDS,
    }
    for name, source in sets.items():
        assert _rust_list(name) == sorted(source), name
    legacy = tuple(
        field
        for field in constants.PLAN_FIELDS
        if field not in _rust_list("PLAN_FIELDS_BEFORE_PIN")
    )
    assert legacy == constants.LEGACY_PLAN_FIELDS


def test_the_rust_orchestration_config_vocabularies_equal_python_contract() -> None:
    """``crates/state/src/orchestration_config.rs`` validates against the same vocabularies as
    ``harness/orchestration/contract.py``."""
    ordered: dict[str, Iterable[object]] = {
        "AUTOPILOT_PROFILES": contract.AUTOPILOT_PROFILES,
        "AUTOPILOT_ON_TICKET_FAILURE": contract.AUTOPILOT_ON_TICKET_FAILURE,
        "AUTOPILOT_FINAL_PR_MODES": contract.AUTOPILOT_FINAL_PR_MODES,
        "LOGGING_LEVELS": contract.LOGGING_LEVELS,
        "LOGGING_ENRICH_FIELDS": contract.LOGGING_ENRICH_FIELDS,
        "LOGGING_WRITE_TO_SINKS": contract.LOGGING_WRITE_TO_SINKS,
    }
    for name, source in ordered.items():
        assert _rust_list(name) == [str(item) for item in source], name
    sets: dict[str, Iterable[str]] = {
        "APPROVAL_POLICIES": contract.APPROVAL_POLICIES,
        "AUTOPILOT_POLICY_FIELDS": contract.AUTOPILOT_POLICY_FIELDS,
        "AUTOPILOT_PLATFORM_BREAKER_FIELDS": contract.AUTOPILOT_PLATFORM_BREAKER_FIELDS,
        "AUTOPILOT_BUDGET_CEILING_FIELDS": contract.AUTOPILOT_BUDGET_CEILING_FIELDS,
        "CODE_REVIEW_REQUIRED_RISK_TRIGGERS": contract.CODE_REVIEW_REQUIRED_RISK_TRIGGERS,
        "LOGGING_FIELDS": contract.LOGGING_FIELDS,
        "LOGGING_MINIMUM_LEVEL_FIELDS": contract.LOGGING_MINIMUM_LEVEL_FIELDS,
        "LOGGING_FILE_SINK_FIELDS": contract.LOGGING_FILE_SINK_FIELDS,
        "LOGGING_SQLITE_SINK_FIELDS": contract.LOGGING_SQLITE_SINK_FIELDS,
    }
    for name, source in sets.items():
        assert _rust_list(name) == sorted(source), name


def test_the_shared_vocabulary_registry_equals_the_rust_vocabularies() -> None:
    """``crates/state/tests/registry_drift.rs`` checks the same fixture against the Rust
    constants, so a value that drifts on either side fails one of the two tests."""
    registry = json.loads(
        (FIXTURES / "vocabulary_registry.json").read_text(encoding="utf-8")
    )

    assert registry == {name: _rust_list(name) for name in _rust_names()}


def test_the_rust_bugfix_module_names_the_hotfix_target_prefix() -> None:
    rust = (STATE_CRATE / "src/bugfix.rs").read_text(encoding="utf-8")

    assert (
        "pub const BUGFIX_HOTFIX_TARGET_PREFIX: &str = "
        f'"{constants.BUGFIX_HOTFIX_TARGET_PREFIX}";'
    ) in rust


def test_the_store_schema_checks_the_bugfix_vocabularies() -> None:
    """The CHECK of the batch columns of schema version 9 lists the Python vocabularies."""
    schema = (STATE_CRATE / "src/schema.rs").read_text(encoding="utf-8")

    kinds = " ".join(schema.split())
    assert all(
        f"COALESCE(kind, '') = '{kind}'" in kinds for kind in constants.BATCH_KINDS
    )
    stages = ", ".join(f"'{stage}'" for stage in constants.BugfixStage)
    assert stages in " ".join(schema.replace('"', " ").split())


def test_the_rust_policy_names_the_approver_of_the_automatic_policy() -> None:
    rust = (STATE_CRATE / "src/policy.rs").read_text(encoding="utf-8")

    assert f'const AUTO_APPROVER: &str = "{approval.AUTO_APPROVER}";' in rust


def test_the_state_fixture_of_the_rust_tests_passes_ledger_validate(
    tmp_path: Path,
) -> None:
    """The fixture stands for a state the 1.x installation wrote: it must be one it accepts."""
    state = tmp_path / ".harness/orchestration/state"
    shutil.copytree(FIXTURES / "legacy_v3", state)

    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "harness/orchestration/coordinator.py"),
            "--repo",
            str(tmp_path),
            "ledger",
            "validate",
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PYTHONPATH": str(ROOT),
            "PATH": "",
            # Windows cannot load asyncio's sockets without its system root.
            **{k: v for k, v in os.environ.items() if k.upper() == "SYSTEMROOT"},
        },
    )

    assert result.returncode == 0, result.stderr
