"""The run of a ``mutation-qa`` dispatch inside the QA lane (ADR 0054, section 1).

``qa_lane`` owns the queue, the lease, the rollback of a failed run and the acceptance of the
report. This module owns only what runs between them: the prepared checkout, the mutation engine in
the process of the coordinator, and the evidence and the report of the run. The candidate worktree
takes no part in it: mutants live in a disposable checkout of the candidate.
"""

from __future__ import annotations

import shlex
import shutil
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

from ..gate_runner.gate_runner import (
    QA_STAGE_PREPARATION,
    RUN_ALWAYS,
    CleanRoomPolicy,
    CommandGroup,
    EvidenceContext,
    GateRunnerError,
    GroupContext,
    PlannedStage,
    StageCommand,
    build_stage_evidence,
    format_command_log,
    project_python,
    sanitise,
    stage_ids,
)
from ..repo_map.change_impact import ChangedPath, production_paths
from ..storage import storage_path
from . import mutation_phase, qa_lane, qa_lease
from .core.config import _qa_preparation_commands
from .core.constants import MAX_CHECK_EVIDENCE_CHARS
from .core.utils import CoordinatorError, JsonObject
from .mutation import (
    AdapterRuntime,
    MutationBaselineError,
    MutationError,
    MutationRun,
    run_mutation,
    select_adapter,
)

EXIT_CODES = {"pass": 0, "fail": 1, "not_run": 2}
_BLOCKED_ACTIONS = {
    mutation_phase.REASON_PREPARATION: "восстановить окружение QA и повторить фазу на том же candidate",
    mutation_phase.REASON_TOOL: "исправить инструмент мутаций и повторить фазу на том же candidate",
    mutation_phase.REASON_BASELINE: "устранить нестабильность тестов и повторить фазу на том же candidate",
    mutation_phase.REASON_PARTIAL: "увеличить stage_timeout_seconds в новом batch или повторить фазу",
    mutation_phase.REASON_UNDECIDED: "разобрать timeout и error мутантов и повторить фазу",
}


@dataclass(frozen=True)
class _Execution:
    """What one run left: the prepared commands, the engine run or the reason it has none, and
    the text that explains the result."""

    prepared: Sequence[StageCommand]
    unreached: Sequence[str]
    log: str
    run: MutationRun | None
    reason: str | None
    summary: str
    duration_ms: int


def _changed(plan: Mapping[str, object]) -> tuple[ChangedPath, ...]:
    """The diff the approved plan pinned; the run never computes one of its own."""
    impact = cast(Mapping[str, list[JsonObject]], plan["impact"])
    return tuple(
        ChangedPath(item["status"], item["path"], item["old_path"]) for item in impact["changed"]
    )


def _summary(run: MutationRun, reason: str | None) -> str:
    report = run.report
    counts = ", ".join(f"{name}={value}" for name, value in report.counts.items())
    score = "none" if report.score is None else f"{report.score:.4f}"
    return (
        f"mutation score {score} (min_score {report.min_score:g}); {counts}; "
        f"not executed: {len(report.not_executed)}; completeness: {report.completeness}"
        + (f"; reason: {reason}" if reason else "")
    )


def _mutate(
    repo: Path, checkout: Path, scratch: Path, dispatch: JsonObject, stage: JsonObject
) -> tuple[MutationRun | None, str | None, str]:
    """Run the engine in the prepared checkout: the run, its reason and its summary."""
    frozen = dispatch[mutation_phase.POLICY_FIELD]
    policy = mutation_phase.core_policy(frozen)
    changed = _changed(dispatch["verification_plan"])
    try:
        run = run_mutation(
            checkout,
            changed,
            policy,
            adapter=select_adapter(
                frozen["tools"],
                production_paths(changed, exclude_paths=policy.exclude_paths).files,
                AdapterRuntime(project_python(checkout), scratch),
            ),
            tests=stage["nodeids"],
            environment_fingerprint=stage["environment_fingerprint"],
            # A blocking run starts cold: it neither reads nor writes the cache.
            cache_dir=storage_path(repo, "cache", "mutation")
            if policy.mode == mutation_phase.MODE_ADVISORY
            else None,
        )
    except MutationBaselineError as exc:
        return None, mutation_phase.REASON_BASELINE, f"{exc.message}\n{exc.remedy}"
    except MutationError as exc:
        # A broken waivers file ends here too: the run cannot start and says nothing on the code.
        return None, mutation_phase.REASON_TOOL, f"{exc.message}\n{exc.remedy}"
    reason = mutation_phase.reason_of(run.report)
    return run, reason, _summary(run, reason)


def _execute(policy: CleanRoomPolicy, dispatch: JsonObject, stage: JsonObject) -> _Execution:
    """Prepare a disposable checkout of the candidate, then mutate it."""
    preparation = _qa_preparation_commands(qa_lane.pinned_config(dispatch))
    outputs: list[str] = []
    with policy.checkout() as checkout:
        prepared, unreached = [], []
        if preparation:
            (group,) = policy.executor().run_groups(
                [CommandGroup(QA_STAGE_PREPARATION, preparation, RUN_ALWAYS, True)],
                checkout,
                GroupContext(outputs, time.monotonic(), policy.is_cold),
            )
            prepared, unreached = group.ran, group.unreached
        started = time.monotonic()
        broken = next((item for item in prepared if item.exit_code != 0), None)
        if broken is not None:
            summary = f"preparation command `{broken.command}` failed with exit code {broken.exit_code}"
            return _Execution(
                prepared,
                unreached,
                "\n".join(outputs),
                None,
                mutation_phase.REASON_PREPARATION,
                summary,
                0,
            )
        # Beside the checkout, not in it: the engine must leave the tree of the candidate as it is.
        scratch = Path(tempfile.mkdtemp(prefix="scratch-", dir=checkout.parent))
        try:
            run, reason, summary = _mutate(policy.repository, checkout, scratch, dispatch, stage)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        duration = round((time.monotonic() - started) * 1000)
    return _Execution(
        prepared, unreached, "\n".join(outputs), run, reason, sanitise(summary), duration
    )


def _evidence(
    policy: CleanRoomPolicy,
    context: EvidenceContext,
    stage: JsonObject,
    execution: _Execution,
    check: str,
) -> tuple[qa_lane.GateRun, str]:
    """The log, the check and the stage evidence of a run, with the id of its mutation stage."""
    command = shlex.join(stage["argv"])
    empty = execution.reason == mutation_phase.REASON_NO_MUTANTS
    stage_id = mutation_phase.REASON_NO_MUTANTS if empty else str(stage["stage_id"])
    started = not empty and execution.reason != mutation_phase.REASON_PREPARATION
    text = execution.log
    ran: StageCommand | None = None
    if started:
        block = format_command_log(command, EXIT_CODES[check], execution.summary)
        text = "\n".join(part for part in (text, block) if part)
        ran = StageCommand(
            command=command,
            executed=command,
            exit_code=EXIT_CODES[check],
            output=execution.summary,
            stdout=execution.summary,
            duration_ms=execution.duration_ms,
            not_run=check == "not_run",
        )
    else:
        text = "\n".join(part for part in (text, f"{command}: {execution.summary}\n") if part)
    prepared: list[StageCommand | None] = [*execution.prepared, *(None for _ in execution.unreached)]
    bundle = build_stage_evidence(
        replace(
            context,
            planned=(
                PlannedStage(stage_id, stage["kind"], stage["selection"], tuple(stage["nodeids"]) or None),
            ),
        ),
        [
            *zip(stage_ids(QA_STAGE_PREPARATION, len(prepared)), prepared),
            (stage_id, ran),
        ],
        mutation_reports={stage_id: execution.run.report_text} if execution.run else None,
    )
    evidence = " ".join(execution.summary.split())[:MAX_CHECK_EVIDENCE_CHARS]
    entry = {"command": command, "result": check, "evidence": evidence}
    if check == "not_run":
        entry["not_run_reason"] = str(execution.reason)
    return qa_lane.GateRun(policy, None, text, [entry], bundle, {}), stage_id


def _report(
    dispatch: JsonObject,
    execution: _Execution,
    decided: mutation_phase.Verdict,
    gates: qa_lane.GateRun,
    evidence: qa_lane.PersistedEvidence,
    stage_id: str,
) -> JsonObject:
    """The completion report of the phase; ``mutation_phase.report_problem`` checks the same facts."""
    policy = dispatch[mutation_phase.POLICY_FIELD]
    engine = execution.run.report if execution.run else None
    stored = next(
        item.mutation_report
        for item in gates.bundle.document.stages  # type: ignore[union-attr]
        if item.stage_id == stage_id
    )
    none = {"status": "none", "details": ""}
    summary = gates.checks[0]["evidence"]
    blockers, risks, action = none, none, "принять отчёт"
    if decided.outcome == "blocked":
        action = _BLOCKED_ACTIONS[str(execution.reason)]
        details = f"Мутационный прогон не дал оценки ({execution.reason}): {summary}"
        blockers = {"status": "present", "details": details}
    elif decided.outcome == "failed":
        details = f"Мутационная оценка ниже порога, тесты нужно усилить: {summary}"
        blockers, action = {"status": "present", "details": details}, "вернуть работу developer"
    elif decided.risk:
        risks = {"status": "present", "details": f"Режим advisory, publish не блокируется: {summary}"}
    return {
        "dispatch_id": dispatch["dispatch_id"],
        "ticket": dispatch["ticket"],
        "role": dispatch["role"],
        "outcome": decided.outcome,
        "output": f"Фаза mutation-qa ({policy['mode']}): {summary}; полный вывод: "
        f"{evidence.artifact.as_posix()} (sha256:{evidence.checksum})",
        "commit_sha": "not applicable — read-only role",
        "changed_files": [],
        "checks_run": gates.checks,
        "risks": risks,
        "blockers": blockers,
        "next_coordinator_action": action,
        "report_language": "ru",
        "qa_artifact": {"path": evidence.artifact.as_posix(), "sha256": evidence.checksum},
        "mutation": {
            "mode": policy["mode"],
            "policy_sha256": dispatch[mutation_phase.POLICY_SHA256_FIELD],
            "tool": dispatch["verification_plan"]["stages"][0]["argv"][1],
            "reason": execution.reason,
            "completeness": None if engine is None else engine.completeness,
            "result": decided.check,
            "score": None if engine is None else engine.score,
            "min_score": policy["min_score"],
            "report": None if stored is None else stored.to_json(),
        },
    }


def run(lane: qa_lane.AcquiredLane, repo: Path, lease_seconds: int) -> JsonObject:
    """Execute an admitted ``mutation-qa`` dispatch; any failure returns it to ``approved``."""
    dispatch = lane.dispatch
    stage = dispatch["verification_plan"]["stages"][0]
    with lane.undo_on_failure(
        "mutation-run",
        expected=GateRunnerError,
        translate=lambda exc: CoordinatorError(exc.message, remedy=exc.remedy),
    ):
        with qa_lease.heartbeat(lane.ledger, lane.lease, lease_seconds):
            clean_room = CleanRoomPolicy(repo, dispatch["candidate_commit"])
            execution = _execute(clean_room, dispatch, stage)
            policy = dispatch[mutation_phase.POLICY_FIELD]
            decided = mutation_phase.verdict(
                policy["mode"],
                execution.reason,
                None if execution.run is None else execution.run.report.score,
                policy["min_score"],
            )
            context = qa_lane.evidence_context(repo, dispatch["candidate_commit"], dispatch)
            gates, stage_id = _evidence(clean_room, context, stage, execution, decided.check)
    evidence = qa_lane.persist_evidence(lane, gates)
    return lane.accept_and_release(
        repo,
        lambda: _report(dispatch, execution, decided, gates, evidence, stage_id),
        evidence.checksum,
    )
