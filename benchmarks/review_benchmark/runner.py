"""The blind run: every (case, version, repeat) is a session of its own in a fresh checkout."""

from __future__ import annotations

import random
import secrets
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from harness.errors import HarnessError

from .checkout import create_checkout
from .corpus import VERSIONS, Case, Corpus
from .record import (
    MINIMUM_REPEATS,
    Agent,
    Finding,
    RecordedFinding,
    ReproResult,
    RunCase,
    RunRecord,
    Session,
)
from .reviewer import Reviewer
from .sandbox import ReproSandbox


class PlanError(HarnessError):
    """The requested run breaks the protocol."""


@dataclass(frozen=True)
class RunPlan:
    """What to run: one split of one corpus, `repeats` times per version."""

    corpus: Corpus
    repeats: int
    seed: int

    def __post_init__(self) -> None:
        if self.repeats < MINIMUM_REPEATS:
            raise PlanError(
                f"{self.repeats} repeats are not enough",
                remedy=f"pass --repeats {MINIMUM_REPEATS} or more: one run proves nothing",
            )
        if not self.corpus.cases:
            raise PlanError("no case to run", remedy="choose a language the corpus has")


def _run_repro(case: Case, finding: Finding, sandbox: ReproSandbox) -> dict[str, ReproResult] | None:
    """The repro against clean copies of both versions, never against the reviewer's checkout."""
    if finding.repro is None:
        return None
    results = {}
    for version in VERSIONS:
        execution = sandbox.run(case, version, finding.repro)
        results[version] = ReproResult(execution.outcome, execution.invariant_id)
    return results


def _run_session(
    case: Case, version: str, repeat: int, reviewer: Reviewer, sandbox: ReproSandbox
) -> Session:
    with tempfile.TemporaryDirectory(prefix="review-", ignore_cleanup_errors=True) as scratch:
        checkout = Path(scratch) / secrets.token_hex(8)
        checkout.mkdir()
        create_checkout(case, version, checkout)
        review = reviewer.review(checkout)
    return Session(
        case_id=case.case_id,
        version=version,
        repeat=repeat,
        reason=review.reason,
        duration_ms=review.duration_ms,
        usage=review.usage,
        findings=tuple(
            RecordedFinding(secrets.token_hex(8), finding, _run_repro(case, finding, sandbox))
            for finding in review.findings
        ),
    )


def execute_run(
    plan: RunPlan, agent: Agent, reviewer: Reviewer, sandbox: ReproSandbox
) -> RunRecord:
    """Run every session in a shuffled order and record the raw facts."""
    started = datetime.now(UTC)
    order = [
        (case, version, repeat)
        for case in plan.corpus.cases
        for version in VERSIONS
        for repeat in range(1, plan.repeats + 1)
    ]
    random.Random(plan.seed).shuffle(order)
    sessions = [_run_session(*item, reviewer, sandbox) for item in order]
    return RunRecord(
        run_id=f"{started:%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}",
        started_at=started.isoformat(timespec="seconds"),
        seed=plan.seed,
        corpus_version=plan.corpus.version,
        split=plan.corpus.split,
        manifest_sha256=plan.corpus.manifest_sha256,
        cases=tuple(
            RunCase(case.case_id, case.category, case.language, case.label)
            for case in plan.corpus.cases
        ),
        reviewer=agent,
        repeats=plan.repeats,
        sessions=tuple(sessions),
    )
