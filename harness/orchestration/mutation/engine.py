"""`run_mutation`: the one public entry of the mutation core (ADR 0054).

Order: production scope → adapter discovery → sampling → execution → waivers → scoring →
comparison fingerprint → `mutation-report.v1`. Mutants only come from changed production files.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ...repo_map.change_impact import ChangedPath, production_paths
from .cache import cache_allowed, cache_key, read_cached, write_cached
from .fingerprint import comparison_fingerprint, default_environment_fingerprint
from .model import (
    AdapterIdentity,
    MutantCandidate,
    MutantResult,
    MutationError,
    MutationPolicy,
)
from .planner import CategoryCounter, SamplingPlan, plan_mutants
from .registry import ExecutionLimits, ExecutionResult, MutationAdapter
from .report import MutantRecord, MutationReport, parse, render
from .scoring import score_outcomes
from .waivers import Waiver, apply_waivers, load_waivers

EXCLUDED_UNSUPPORTED = "unsupported-language"


@dataclass(frozen=True)
class MutationRun:
    """The rendered report, its parsed form and whether it came from the local cache."""

    report_text: str
    report: MutationReport
    cache_hit: bool


def _scope(
    changed: Sequence[ChangedPath], policy: MutationPolicy, adapter: MutationAdapter
) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
    scope = production_paths(changed, exclude_paths=policy.exclude_paths)
    files = tuple(
        path for path in scope.files if PurePosixPath(path).suffix in adapter.suffixes
    )
    unsupported = {
        (path, EXCLUDED_UNSUPPORTED) for path in scope.files if path not in files
    }
    return files, tuple(sorted(set(scope.excluded) | unsupported))


def _limits(policy: MutationPolicy) -> ExecutionLimits:
    return ExecutionLimits(
        policy.stage_timeout_seconds,
        policy.per_mutant_timeout_min_seconds,
        policy.per_mutant_timeout_multiplier,
        policy.per_mutant_timeout_cap_seconds,
        policy.baseline_runs,
    )


def _record(candidate: MutantCandidate, result: MutantResult) -> MutantRecord:
    return MutantRecord(
        mutant_fingerprint=candidate.fingerprint,
        file=candidate.path,
        line=candidate.line,
        col=candidate.col,
        symbol=candidate.symbol,
        category=candidate.category,
        operator_id=candidate.operator_id,
        diff=candidate.normalized_diff,
        outcome=result.outcome,
        original_outcome=None,
        candidate_tests=tuple(sorted(result.candidate_tests)),
        waiver=None,
    )


def _executed(
    plan: SamplingPlan, execution: ExecutionResult
) -> tuple[tuple[MutantRecord, ...], tuple[CategoryCounter, ...]]:
    """Records in sampling order and the counters with their `executed` values."""
    results = {item.fingerprint: item for item in execution.results}
    records = tuple(
        _record(candidate, results[candidate.fingerprint])
        for candidate in plan.selected
        if candidate.fingerprint in results
    )
    counters = tuple(
        CategoryCounter(
            item.category,
            item.available,
            item.selected,
            sum(1 for record in records if record.category == item.category),
        )
        for item in plan.counters
    )
    return records, counters


def run_mutation(
    workspace: Path,
    changed: Sequence[ChangedPath],
    policy: MutationPolicy,
    *,
    adapter: MutationAdapter,
    tests: Sequence[str] = (),
    image_digest: str | None = None,
    environment_fingerprint: str | None = None,
    diagnostic: bool = False,
    cache_dir: Path | None = None,
) -> MutationRun:
    """Mutate the changed production files of `workspace` and return `mutation-report.v1`.

    `changed` is `ImpactSet.changed`; `adapter` comes from `adapter_for(name)`. `mode: off`
    refuses to run unless the run is a local diagnostic one. `cache_dir` serves only advisory and
    diagnostic runs: a `blocking` run neither reads nor writes it.
    """
    if policy.mode == "off" and not diagnostic:
        raise MutationError(
            "mutation testing is off",
            remedy="set mutation mode to advisory or blocking, or run a local diagnostic run",
        )
    waivers_path = workspace / policy.waivers_path
    waivers = load_waivers(waivers_path)
    identity = adapter.identity()
    environment = environment_fingerprint or default_environment_fingerprint(
        identity, image_digest
    )
    key: str | None = None
    if cache_dir is not None and cache_allowed(
        policy.mode, diagnostic=diagnostic, enabled=policy.local_cache_enabled
    ):
        key = cache_key(
            workspace,
            identity=identity,
            suffixes=adapter.suffixes,
            policy=policy,
            waivers_path=waivers_path,
            environment_fingerprint=environment,
            image_digest=image_digest,
            changed=changed,
            tests=tests,
        )
        cached = read_cached(cache_dir, key)
        if cached is not None:
            return MutationRun(cached, parse(cached), cache_hit=True)
    text = _report_text(
        workspace,
        changed,
        policy,
        adapter=adapter,
        tests=tests,
        waivers=waivers,
        identity=identity,
        environment=environment,
        image_digest=image_digest,
        diagnostic=diagnostic,
    )
    report = parse(text)
    # A partial report depends on the speed of one run, so a later run must not repeat it.
    if cache_dir is not None and key is not None and report.completeness == "complete":
        write_cached(cache_dir, key, text)
    return MutationRun(text, report, cache_hit=False)


def _report_text(
    workspace: Path,
    changed: Sequence[ChangedPath],
    policy: MutationPolicy,
    *,
    adapter: MutationAdapter,
    tests: Sequence[str],
    waivers: Sequence[Waiver],
    identity: AdapterIdentity,
    environment: str,
    image_digest: str | None,
    diagnostic: bool,
) -> str:
    """Run the pipeline and render its report."""
    files, excluded = _scope(changed, policy, adapter)
    candidates = adapter.discover(workspace, files) if files else []
    plan = plan_mutants(candidates, policy.categories, policy.max_mutants)
    execution = (
        adapter.execute(workspace, plan.selected, _limits(policy), tests)
        if plan.selected
        else ExecutionResult((), ())
    )
    executed, counters = _executed(plan, execution)
    waived = apply_waivers(
        executed,
        waivers,
        lambda path, symbol: adapter.symbol_body_sha256(workspace, path, symbol),
    )
    records = waived.records
    score = score_outcomes((item.outcome for item in records), policy.min_score)
    production = [
        (path, hashlib.sha256((workspace / path).read_bytes()).hexdigest()) for path in files
    ]
    report = MutationReport(
        tool=identity.tool,
        tool_version=identity.tool_version,
        runtime_name=identity.runtime_name,
        runtime_version=identity.runtime_version,
        image_digest=image_digest,
        environment_fingerprint=environment,
        mode=policy.mode,
        diagnostic=diagnostic,
        scope_files=files,
        scope_excluded=excluded,
        categories=counters,
        mutants=records,
        not_executed=execution.not_executed,
        counts=score.counts,
        denominator=score.denominator,
        score=score.score,
        min_score=float(policy.min_score),
        result=score.result,
        reason=score.reason,
        completeness="partial" if execution.not_executed else "complete",
        comparison_fingerprint=comparison_fingerprint(
            production,
            identity.tool,
            identity.tool_version,
            adapter.operator_ids(),
            policy.categories,
            [item.fingerprint for item in plan.selected],
            environment,
        ),
        waivers_applied=waived.applied,
        waivers_stale=waived.stale,
    )
    return render(report.to_json())
