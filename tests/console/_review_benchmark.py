"""Runs of the Review benchmark (ADR 0055) for the console tests, stored by the benchmark's own
`write_run`, so the console reads exactly what the research track writes."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from benchmarks.review_benchmark.cli import write_run
from benchmarks.review_benchmark.corpus import Label
from benchmarks.review_benchmark.record import (
    Advice,
    Agent,
    Finding,
    RecordedFinding,
    ReproResult,
    RunCase,
    RunRecord,
    Session,
    Usage,
)

BASELINE = "20261227T101500Z-0a1b2c3d"
VARIANT = "20261228T090000Z-4e5f6a7b"
GENERATED = "2026-12-28T12:00:00+00:00"
INVARIANT = "page-count-minimal"
CASES = (
    RunCase(
        "py-001", "boundary-condition", "python",
        Label(INVARIANT, "pagination.py", "page_count", (12, 12)),
    ),
    RunCase(
        "py-003", "state-invariant", "python",
        Label("order-closed-once", "orders.py", "close", (20, 24)),
    ),
)
DEFECT = Finding("pagination.py", "page_count", 12, 12, INVARIANT, "Лишняя страница", "assert 1")
UNPROVEN = Finding("pagination.py", "page_count", 12, 12, INVARIANT, "Лишняя страница", None)
SIDE = Finding("pagination.py", None, 3, 4, INVARIANT, "Нет проверки размера", None)
SEPARATES = {
    "faulty": ReproResult("violated", INVARIANT),
    "correct": ReproResult("holds", None),
}
Findings = Mapping[tuple[str, int], Sequence[RecordedFinding]]
# One finding the machine confirms, a disputed one and a side finding on the correct version.
FINDINGS: Findings = {
    ("faulty", 1): (
        RecordedFinding("f-proven", DEFECT, SEPARATES),
        # The same defect without a repro: a duplicate the scorer drops.
        RecordedFinding("f-duplicate", UNPROVEN, None),
    ),
    ("faulty", 2): (RecordedFinding("f-disputed", UNPROVEN, None),),
    ("correct", 1): (RecordedFinding("f-side", SIDE, None),),
}


def agent(label: str, model: str = "model-a") -> Agent:
    return Agent(
        label, model, "cli", ("read",), (("SKILL.md", "b" * 64),), {"timeout_seconds": 600}
    )


def record(
    run_id: str = BASELINE,
    findings: Findings = FINDINGS,
    *,
    label: str = "baseline",
    corpus_version: str = "1.0.0",
    incomplete: Sequence[tuple[str, int]] = (),
) -> RunRecord:
    """Three repeats of both cases; `findings` and `incomplete` belong to the first case."""
    sessions = tuple(
        Session(
            case_id=case.case_id,
            version=version,
            repeat=repeat,
            reason="timeout"
            if case == CASES[0] and (version, repeat) in incomplete
            else None,
            duration_ms=1500,
            usage=Usage(1200, 0.25),
            findings=tuple(findings.get((version, repeat), ())) if case == CASES[0] else (),
        )
        for case in CASES
        for version in ("faulty", "correct")
        for repeat in (1, 2, 3)
    )
    return RunRecord(
        run_id=run_id,
        started_at=GENERATED,
        seed=1,
        corpus_version=corpus_version,
        split="calibration",
        manifest_sha256="a" * 64,
        cases=CASES,
        reviewer=agent(label),
        repeats=3,
        sessions=sessions,
        adjudicator=agent("judge", "model-b"),
        advice=(Advice("f-disputed", "confirmed-TP", "Дефект виден в коде"),),
    )


def runs_directory(repo: Path) -> Path:
    return repo / ".harness" / ".sandboxes" / "reports" / "review-benchmark"


def store(repo: Path, run: RunRecord) -> Path:
    """The run directory as `run` leaves it below the project's storage."""
    directory = runs_directory(repo) / run.run_id
    write_run(directory, run, GENERATED)
    return directory


# -- the web fixtures -------------------------------------------------------------------------

OLD_CORPUS = "20261226T080000Z-1111aaaa"
EDITED = "20261225T080000Z-2222bbbb"
BROKEN = "20261224T080000Z-3333cccc"
WEB_DIRECTORY = "/work/project/.harness/.sandboxes/reports/review-benchmark"


def store_web_runs(repo: Path) -> None:
    """The runs of `tests/web/fixtures/review-benchmark-*.json`: a complete variant, a baseline with
    open disputes, a run of an older corpus with a timeout, an edited report and a broken file."""
    proven = FINDINGS[("faulty", 1)][:1]
    store(repo, record(VARIANT, {("faulty", n): proven for n in (1, 2, 3)}, label="variant"))
    store(repo, record())
    store(
        repo,
        record(
            OLD_CORPUS, {("faulty", 1): proven}, corpus_version="0.9.0", incomplete=[("faulty", 3)]
        ),
    )
    report = store(repo, record(EDITED, {})) / "report.json"
    text = report.read_text(encoding="utf-8")
    report.write_text(text.replace('"tokens": 14400', '"tokens": 1'), encoding="utf-8")
    (store(repo, record(BROKEN, {})) / "adjudications.json").write_text("{}", encoding="utf-8")
