"""The runs of the Review benchmark (ADR 0055) below `reports/review-benchmark/` of the project's
storage, for the «Review benchmark» section.

The formats and the scorer belong to `benchmarks/review_benchmark/`; this is the one console module
that imports them, and only inside its functions: the release archive ships the console without
`benchmarks/`, and there the section is `unavailable` instead of breaking the server.

`adjudicate` is the only write: it replaces `adjudications.json` and the `report.json` computed
from it, and nothing else; `run.json` and the code under review are never changed."""

from __future__ import annotations

import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from harness.errors import HarnessError
from harness.storage import storage_path

from ....json_types import JsonObject
from ...kernel.protocol import REVIEW_RUN_ID

if TYPE_CHECKING:
    from benchmarks.review_benchmark.adjudications import Adjudications
    from benchmarks.review_benchmark.record import RunRecord

# How many of the newest runs one snapshot carries.
MAX_RUNS = 50
PACKAGE_MISSING = "package-missing"
# What makes a readable run `stale`; another cause is the message of the scorer.
OUTDATED = "report-outdated"
RUN_ID_MISMATCH = "run-id-mismatch"


def _package_missing(exc: ModuleNotFoundError) -> bool:
    """True when the benchmark package itself is absent, not something it imports."""
    return (exc.name or "").split(".")[0] == "benchmarks"


def _runs_directory(repo: Path) -> Path:
    return storage_path(repo, "reports", "review-benchmark")


def _load(directory: Path) -> tuple[RunRecord, Adjudications]:
    from benchmarks.review_benchmark.adjudications import parse_adjudications
    from benchmarks.review_benchmark.record import parse_run

    return (
        parse_run((directory / "run.json").read_text(encoding="utf-8")),
        parse_adjudications((directory / "adjudications.json").read_text(encoding="utf-8")),
    )


def _score_problem(
    run_id: str, record: RunRecord, decisions: Adjudications, report: JsonObject, content: str
) -> str:
    """Why the report is not what the raw facts and the decisions give; empty when it is."""
    from benchmarks.review_benchmark.report import render_report
    from benchmarks.review_benchmark.scorer import score_run

    if not run_id == record.run_id == report["run_id"]:
        return RUN_ID_MISMATCH
    try:
        expected = render_report(score_run(record, decisions, str(report["generated_at"])))
    except HarnessError as exc:
        return exc.message
    return "" if content == expected else OUTDATED


def _read_run(directory: Path) -> JsonObject:
    """One entry of the run list; a run that cannot be read never hides the others."""
    from benchmarks.review_benchmark.report import parse_report

    run_id = directory.name
    try:
        record, decisions = _load(directory)
        content = (directory / "report.json").read_text(encoding="utf-8")
        report = dict(parse_report(content))
    except HarnessError as exc:
        return {"run_id": run_id, "state": "invalid", "problem": exc.message, "report": None}
    except (OSError, ValueError) as exc:
        return {
            "run_id": run_id,
            "state": "invalid",
            "problem": str(exc) or type(exc).__name__,
            "report": None,
        }
    problem = _score_problem(run_id, record, decisions, report, content)
    return {
        "run_id": run_id,
        "state": "stale" if problem else "ok",
        "problem": problem,
        "report": report,
    }


def collect_runs(repo: Path) -> JsonObject:
    """The newest runs with their reports, each checked against its raw facts and decisions."""
    try:
        import benchmarks.review_benchmark.report  # noqa: F401
    except ModuleNotFoundError as exc:
        if not _package_missing(exc):
            raise
        return {
            "state": "unavailable",
            "reason": PACKAGE_MISSING,
            "directory": "",
            "hidden": 0,
            "runs": [],
        }
    root = _runs_directory(repo)
    # A link could lead out of the storage, so only a real directory is a run.
    found = sorted(
        (
            path
            for path in (root.iterdir() if root.is_dir() else ())
            if re.fullmatch(REVIEW_RUN_ID, path.name) and not path.is_symlink() and path.is_dir()
        ),
        key=lambda path: path.name,
        reverse=True,
    )
    return {
        "state": "ready",
        "reason": "",
        "directory": str(root),
        "hidden": max(0, len(found) - MAX_RUNS),
        "runs": [_read_run(path) for path in found[:MAX_RUNS]],
    }


def _run_directory(repo: Path, run_id: str) -> Path | None:
    """The directory of a known run; None for any other id."""
    if re.fullmatch(REVIEW_RUN_ID, run_id) is None:
        return None
    directory = storage_path(repo, "reports", "review-benchmark", run_id)
    return directory if not directory.is_symlink() and directory.is_dir() else None


def read_findings(repo: Path, run_id: str) -> JsonObject | None:
    """The unique findings of one run with the machine verdict, the advice and the human
    decision; None for an unknown run."""
    directory = _run_directory(repo, run_id)
    if directory is None:
        return None
    from benchmarks.review_benchmark.scorer import machine_verdicts

    record, decisions = _load(directory)
    cases = {case.case_id: case for case in record.cases}
    advice = {item.finding_id: item for item in record.advice}
    decided = {item.finding_id: item for item in decisions.decisions}
    findings = []
    for entry in machine_verdicts(record):
        item, session = entry.item.to_json(), entry.session
        case, finding_id = cases[session.case_id], entry.item.finding_id
        advised, decision = advice.get(finding_id), decided.get(finding_id)
        findings.append(
            {
                **entry.item.finding.to_json(),
                "finding_id": finding_id,
                "repro_results": item["repro_results"],
                "case_id": case.case_id,
                "category": case.category,
                "language": case.language,
                "label": case.label.to_json(),
                "version": session.version,
                "repeat": session.repeat,
                "reason": entry.reason,
                "machine_verdict": entry.verdict,
                "advice": None
                if advised is None
                else {"verdict": advised.verdict, "rationale": advised.rationale},
                "decision": None
                if decision is None
                else {
                    "verdict": decision.verdict,
                    "adjudicated_by": decision.adjudicated_by,
                    "adjudicated_at": decision.adjudicated_at,
                    "rationale": decision.rationale,
                },
            }
        )
    return {
        "run_id": run_id,
        "corpus_version": record.corpus_version,
        "split": record.split,
        "adjudications_sha256": decisions.sha256,
        "findings": findings,
    }


def _write_atomically(path: Path, content: str) -> None:
    """Replace the file by a complete new one: a reader never sees a part of it."""
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=f".{path.name}.", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(content.encode("utf-8"))
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def adjudicate(
    repo: Path,
    *,
    run: str,
    finding: str,
    verdict: str,
    by: str,
    rationale: str,
    expected: str,
    now: datetime,
) -> JsonObject:
    """Store the verdict of a human on one finding and score the run again.

    `expected` is the hash of the decisions the human saw. Everything is checked in memory first,
    so a refused decision leaves both files as they were. `adjudications.json` is written before
    `report.json`: a failure between them leaves a `stale` run that a retry or `score` repairs."""
    outcome: JsonObject = {
        "run_id": run,
        "finding_id": finding,
        "result": "refused",
        "reason": None,
        "message": "",
        "replaced": False,
        "adjudications_sha256": "",
    }
    try:
        from benchmarks.review_benchmark.adjudications import (
            Adjudications,
            Decision,
            parse_adjudications,
        )
        from benchmarks.review_benchmark.report import parse_report, render_report
        from benchmarks.review_benchmark.scorer import score_run
    except ModuleNotFoundError as exc:
        if not _package_missing(exc):
            raise
        return {**outcome, "reason": "unavailable", "message": str(exc)}
    directory = _run_directory(repo, run)
    if directory is None:
        return {**outcome, "reason": "not_found"}
    moment = now.astimezone(UTC)
    try:
        record, current = _load(directory)
        outcome["adjudications_sha256"] = current.sha256
        if current.sha256 != expected:
            return {**outcome, "reason": "stale"}
        decision = Decision(finding, verdict, by, moment.date().isoformat(), rationale)
        others = tuple(item for item in current.decisions if item.finding_id != finding)
        decided = Adjudications(current.run_id, current.run_sha256, (*others, decision))
        # The parsers of the benchmark judge the new files exactly as a later `score` will.
        content = decided.text()
        parse_adjudications(content)
        report = render_report(score_run(record, decided, moment.isoformat(timespec="seconds")))
        parse_report(report)
    except HarnessError as exc:
        return {**outcome, "reason": "invalid", "message": exc.message}
    except (OSError, ValueError) as exc:
        return {**outcome, "reason": "invalid", "message": str(exc) or type(exc).__name__}
    try:
        _write_atomically(directory / "adjudications.json", content)
        outcome["adjudications_sha256"] = decided.sha256
        _write_atomically(directory / "report.json", report)
    except OSError as exc:
        return {
            **outcome, "result": "write_error", "reason": "write_failed", "message": str(exc)
        }
    return {**outcome, "result": "changed", "replaced": len(others) < len(current.decisions)}


class ReviewBenchmarkFacts:
    """The `ReviewBenchmarkReader` of a project's files."""

    def runs(self, repo: Path) -> JsonObject:
        return collect_runs(repo)

    def findings(self, repo: Path, run_id: str) -> JsonObject | None:
        return read_findings(repo, run_id)
