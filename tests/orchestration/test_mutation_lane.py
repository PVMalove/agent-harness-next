"""``qa run`` of a ``mutation-qa`` dispatch: the lane, the engine and the evidence (ADR 0054)."""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import cast

import pytest

from harness.gate_runner import stage_evidence
from harness.gate_runner.gate_runner import parse_evidence_trailer
from harness.health.mutation_policy import DEFAULTS
from harness.orchestration import (
    mutation_lane,
    mutation_phase,
    operational_guards,
    qa_lane,
    verification_plan,
)
from harness.orchestration.core.utils import CoordinatorError, JsonObject
from harness.orchestration.ledger import (
    BatchRecord,
    DispatchRecord,
    DispatchStatusRecord,
    LifecycleLedger,
    PlanRecord,
)
from harness.orchestration.mutation import (
    AdapterRuntime,
    ExecutionLimits,
    ExecutionResult,
    MutantCandidate,
    MutantResult,
    MutationAdapter,
    MutationToolError,
    parse,
    registry,
    select_adapter,
)
from harness.orchestration.pinned_configuration import snapshot
from harness.repo_map.change_impact import compute_change_impact
from tests.orchestration.legacy_state import seed_file_ledger
from tests.orchestration.test_mutation_selection import FakeCsharp
from tests.orchestration.test_qa_lane import BATCH_ID, DISPATCH_ID, _Ops

CORE = "def within(x, limit):\n    return x <= limit\n"
STRONG = """\
from core import within


def test_edge():
    assert within(3, 3) is True
    assert within(4, 3) is False
"""
WEAK = "from core import within\n\n\ndef test_call():\n    within(1, 3)\n"
FAILING = "def test_broken():\n    assert False\n"


def _git(repo: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *arguments], check=True, capture_output=True, text=True
    ).stdout.strip()


class Lane:
    """A real repository and a real file ledger with one approved ``mutation-qa`` dispatch."""

    def __init__(self, tmp_path: Path) -> None:
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "--quiet")
        _git(self.repo, "config", "user.email", "test@example.invalid")
        _git(self.repo, "config", "user.name", "Test")
        (self.repo / ".gitignore").write_text(".harness/\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "--quiet", "-m", "base")
        self.base = _git(self.repo, "rev-parse", "HEAD")
        self.reports: list[JsonObject] = []

    def seed(
        self,
        mode: str,
        tests: str = STRONG,
        *,
        config: JsonObject | None = None,
        files: dict[str, str] | None = None,
        **policy: object,
    ) -> None:
        for name, text in (files or {"core.py": CORE, "test_core.py": tests}).items():
            (self.repo / name).write_text(text, encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "--quiet", "-m", "change")
        self.candidate = _git(self.repo, "rev-parse", "HEAD")
        frozen: JsonObject = {**DEFAULTS, "mode": mode, **policy}
        impact = compute_change_impact(self.repo, self.base, self.candidate)
        plan: JsonObject = {
            "base_sha": self.base,
            "candidate_sha": self.candidate,
            "role": "mutation-qa",
            "impact": impact.to_json(),
            "stages": [
                {
                    "stage_id": "mutation-1",
                    "kind": "mutation",
                    "argv": ["mutation-qa", "python-ast"],
                    "timeout_seconds": frozen["stage_timeout_seconds"],
                    "selection": "changed-files",
                    "nodeids": ["test_core.py"] if files is None else [],
                    "environment_fingerprint": "e" * 64,
                }
            ],
        }
        approved = snapshot(config or {}, {}, {"name": "mutation-qa"})
        self.dispatch: JsonObject = {
            "dispatch_id": DISPATCH_ID,
            "state": "approved",
            "batch_id": BATCH_ID,
            "ticket": "#1",
            "role": "mutation-qa",
            "verification_commands": ["mutation-qa python-ast"],
            "verification_plan": plan,
            "candidate_commit": self.candidate,
            "mutation_policy": frozen,
            "mutation_policy_sha256": operational_guards.policy_digest(frozen),
            "orchestration_policy": {"configuration": approved},
            "transition": {"configuration_sha256": approved["canonical_sha256"]},
        }
        state = self.repo / ".harness/orchestration/state"
        seed_file_ledger(state)
        self.ledger = LifecycleLedger(state)
        records = self.ledger.records_root()
        batch = {
            "batch_id": BATCH_ID,
            "state": "active",
            "coordinator_approval": None,
            "dispatches": [{"dispatch_id": DISPATCH_ID, "state": "approved"}],
        }
        status = {"dispatch_id": DISPATCH_ID, "state": "approved", "updated_at": "now"}
        rows: list[tuple[str, str, JsonObject]] = [
            (PlanRecord.directory, BATCH_ID, {"batch_id": BATCH_ID}),
            (BatchRecord.directory, BATCH_ID, batch),
            (DispatchRecord.directory, DISPATCH_ID, self.dispatch),
            (DispatchStatusRecord.directory, DISPATCH_ID, status),
        ]
        for directory, name, value in rows:
            self.ledger.write_immutable(records / directory / f"{name}.json", value)

    def run(self) -> JsonObject:
        def validate(report: JsonObject, dispatch: JsonObject, *_: object) -> None:
            assert mutation_phase.report_problem(report, dispatch) is None

        def persist(*arguments: object) -> Path:
            self.reports.append(cast(JsonObject, arguments[-1]))
            return self.repo / "report.json"

        ops = _Ops(
            _validate_batch_integrity=lambda root, batch: None,
            _validate_dispatch=lambda *arguments: None,
            _config=lambda repo: {},
            _validate_report=validate,
            _persist_report=persist,
        )
        args = argparse.Namespace(
            repo=str(self.repo), state_dir=None, dispatch=DISPATCH_ID, lease_seconds=None
        )
        qa_lane.run(args, cast(qa_lane.QaWorkflowOps, ops))
        return self.reports[-1]

    def evidence(self, report: JsonObject) -> stage_evidence.StageEvidence:
        """The mutation stage of the evidence document the log of the report links to."""
        root = self.ledger.records_root()
        log = root / "qa-artifacts" / Path(report["qa_artifact"]["path"]).name
        trailer = parse_evidence_trailer(log.read_text(encoding="utf-8").splitlines())
        assert trailer is not None
        document = stage_evidence.parse((root / trailer[0]).read_text(encoding="utf-8"))
        return document.stages[-1]

    def status(self) -> object:
        path = self.ledger.records_root() / DispatchStatusRecord.directory
        return json.loads((path / f"{DISPATCH_ID}.json").read_text(encoding="utf-8"))["state"]


@pytest.fixture
def lane(tmp_path: Path) -> Lane:
    return Lane(tmp_path)


class Spy:
    """The real adapter with a scripted execution; it records every run it was asked for."""

    def __init__(self, inner: MutationAdapter, result: object) -> None:
        self.inner, self.result = inner, result
        self.calls = 0

    def __getattr__(self, name: str) -> object:
        return getattr(self.inner, name)

    def execute(
        self,
        workspace: Path,
        mutants: Sequence[MutantCandidate],
        limits: ExecutionLimits,
        tests: Sequence[str],
    ) -> ExecutionResult:
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        if self.result == "partial":
            return ExecutionResult((), tuple(item.fingerprint for item in mutants))
        return ExecutionResult(
            tuple(MutantResult(item.fingerprint, str(self.result)) for item in mutants), ()
        )


Script = Callable[[object], list[Spy]]


@pytest.fixture
def scripted(monkeypatch: pytest.MonkeyPatch) -> Script:
    def install(result: object) -> list[Spy]:
        spies: list[Spy] = []

        def select(
            tools: Mapping[str, str], files: Sequence[str], runtime: AdapterRuntime | None = None
        ) -> MutationAdapter:
            spies.append(Spy(select_adapter(tools, files, runtime), result))
            return cast(MutationAdapter, spies[-1])

        monkeypatch.setattr(mutation_lane, "select_adapter", select)
        return spies

    return install


def test_a_strong_suite_passes_and_links_the_report_of_the_engine(lane: Lane) -> None:
    lane.seed("blocking")

    report = lane.run()

    assert (report["outcome"], report["checks_run"][0]["result"]) == ("completed", "pass")
    stage = lane.evidence(report)
    assert (stage.kind, stage.selection, stage.result, stage.exit_code) == (
        "mutation",
        "changed-files",
        "pass",
        0,
    )
    assert stage.candidate_sha == lane.candidate
    assert stage.plan_sha256 == verification_plan.plan_sha256(lane.dispatch["verification_plan"])
    assert stage.mutation_report is not None
    assert report["mutation"]["report"] == stage.mutation_report.to_json()
    stored = lane.ledger.records_root() / stage.mutation_report.path
    engine = parse(stored.read_text(encoding="utf-8"))
    assert engine.score == report["mutation"]["score"] == 1.0
    assert engine.environment_fingerprint == "e" * 64


@pytest.mark.parametrize(
    ("mode", "outcome", "field"),
    [("blocking", "failed", "blockers"), ("advisory", "completed", "risks")],
)
def test_a_weak_suite_fails_only_the_blocking_run(
    lane: Lane, mode: str, outcome: str, field: str
) -> None:
    lane.seed(mode, WEAK)

    report = lane.run()

    assert (report["outcome"], report["mutation"]["result"]) == (outcome, "fail")
    assert report[field]["status"] == "present"
    assert lane.evidence(report).exit_code == 1


def test_a_run_leaves_the_candidate_and_the_storage_of_the_lane_clean(lane: Lane) -> None:
    lane.seed("blocking")

    lane.run()

    assert _git(lane.repo, "status", "--porcelain") == ""
    assert _git(lane.repo, "rev-parse", "HEAD") == lane.candidate
    assert list((lane.repo / ".harness/.sandboxes/runs/qa").iterdir()) == []


@pytest.mark.parametrize("mode", ["blocking", "advisory"])
def test_a_failing_baseline_blocks_without_a_mutant(lane: Lane, mode: str) -> None:
    lane.seed(mode, FAILING)

    report = lane.run()

    assert (report["outcome"], report["mutation"]["reason"]) == ("blocked", "baseline-flaky")
    assert report["mutation"]["report"] is None
    assert report["checks_run"][0]["not_run_reason"] == "baseline-flaky"
    stage = lane.evidence(report)
    assert (stage.result, stage.exit_code, stage.mutation_report) == ("not_run", 2, None)


@pytest.mark.parametrize(
    ("result", "reason"),
    [("partial", "partial"), ("timeout", "no-decided-mutants"), ("error", "no-decided-mutants")],
)
@pytest.mark.parametrize(("mode", "outcome"), [("blocking", "blocked"), ("advisory", "completed")])
def test_an_unfinished_run_blocks_only_the_blocking_mode(
    lane: Lane, scripted: Script, result: str, reason: str, mode: str, outcome: str
) -> None:
    scripted(result)
    lane.seed(mode)

    report = lane.run()

    assert (report["outcome"], report["mutation"]["reason"]) == (outcome, reason)
    assert report["mutation"]["completeness"] == (
        "partial" if reason == "partial" else "complete"
    )
    assert report["checks_run"][0]["result"] == "not_run"
    assert report["mutation"]["report"] is not None


def test_a_broken_tool_blocks_the_phase(lane: Lane, scripted: Script) -> None:
    scripted(MutationToolError("no pytest", remedy="install it"))
    lane.seed("advisory")

    report = lane.run()

    assert (report["outcome"], report["mutation"]["reason"]) == ("blocked", "tool-failure")
    assert "no pytest" in report["checks_run"][0]["evidence"]


def test_a_broken_waivers_file_of_the_candidate_blocks_the_phase(lane: Lane) -> None:
    lane.seed(
        "blocking",
        files={"core.py": CORE, "waivers.json": "not json"},
        waivers_path="waivers.json",
    )

    assert lane.run()["mutation"]["reason"] == "tool-failure"


def test_a_change_without_production_code_completes_without_a_score(lane: Lane) -> None:
    lane.seed("blocking", files={"README.md": "text\n"})

    report = lane.run()

    assert (report["outcome"], report["mutation"]["reason"]) == (
        "completed",
        "no-mutants-in-scope",
    )
    stage = lane.evidence(report)
    assert (stage.stage_id, stage.result) == ("no-mutants-in-scope", "not_run")
    assert (stage.exit_code, stage.stdout, stage.stderr) == (None, None, None)


@pytest.mark.parametrize("registered", [False, True])
def test_the_languages_of_the_diff_select_the_adapters_of_the_frozen_policy(
    lane: Lane, monkeypatch: pytest.MonkeyPatch, registered: bool
) -> None:
    if registered:
        monkeypatch.setitem(registry._FACTORIES, "stryker-net", FakeCsharp)
    lane.seed("blocking", files={"core.py": CORE, "test_core.py": STRONG, "Shop.cs": "x"})

    report = lane.run()

    stored = lane.evidence(report).mutation_report
    assert stored is not None
    engine = parse((lane.ledger.records_root() / stored.path).read_text(encoding="utf-8"))
    assert (engine.tool, engine.scope_files, engine.scope_excluded) == (
        ("python-ast+fake-csharp", ("Shop.cs", "core.py"), (("test_core.py", "test"),))
        if registered
        else (
            "python-ast",
            ("core.py",),
            (("Shop.cs", "unsupported-language"), ("test_core.py", "test")),
        )
    )
    assert report["mutation"]["tool"] == "python-ast"


def test_an_excluded_file_selects_no_adapter(
    lane: Lane, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[object] = []
    monkeypatch.setitem(registry._FACTORIES, "stryker-net", made.append)
    lane.seed(
        "blocking",
        files={"core.py": CORE, "test_core.py": STRONG, "Shop.cs": "x"},
        exclude_paths=["*.cs"],
    )

    assert lane.run()["outcome"] == "completed"
    assert made == []


def test_a_failed_preparation_blocks_before_the_engine(lane: Lane, scripted: Script) -> None:
    spies = scripted("killed")
    lane.seed("advisory", config={"qa_preparation": ["exit 3", "true"]})

    report = lane.run()

    assert spies == []
    assert (report["outcome"], report["mutation"]["reason"]) == ("blocked", "preparation-failed")
    stage = lane.evidence(report)
    assert (stage.stage_id, stage.result, stage.exit_code) == ("mutation-1", "not_run", None)


@pytest.mark.parametrize(("mode", "stored"), [("blocking", 0), ("advisory", 1)])
def test_only_an_advisory_run_uses_the_cache(
    lane: Lane, scripted: Script, mode: str, stored: int
) -> None:
    scripted("killed")
    lane.seed(mode)

    lane.run()

    cache = lane.repo / ".harness/.sandboxes/cache/mutation"
    assert len(list(cache.glob("*.json"))) == stored


def test_an_unexpected_failure_returns_the_dispatch_for_another_run(
    lane: Lane, scripted: Script
) -> None:
    scripted(RuntimeError("boom"))
    lane.seed("blocking")

    with pytest.raises(CoordinatorError, match="boom"):
        lane.run()

    assert lane.status() == "approved"
    assert not (lane.ledger.records_root() / "qa-lane/lease.json").exists()
