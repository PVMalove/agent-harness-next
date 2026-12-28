"""Трёхслойный скорер и отчёт `review-benchmark-report.v1` (ADR 0055, issue #1632).

`score_run` — чистая функция: таблица случаев строит запись прогона в памяти и проверяет вердикты,
числители и знаменатели. Сценарии CLI проверяют файлы прогона и пересчёт после решений человека.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from benchmarks.review_benchmark import cli
from benchmarks.review_benchmark.adjudications import (
    Adjudications,
    AdjudicationError,
    Decision,
    parse_adjudications,
)
from benchmarks.review_benchmark.corpus import Label
from benchmarks.review_benchmark.fields import FieldError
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
from benchmarks.review_benchmark.report import DOCUMENT_KEYS, parse_report, render_report
from benchmarks.review_benchmark.scorer import score_run

ROOT = Path(__file__).resolve().parents[2]
NOW = "2026-12-28T12:00:00+00:00"
AGENT = Agent("baseline", "model-a", "cli", ("read",), (), {"timeout_seconds": 20})
LABEL = Label("page-count-minimal", "pagination.py", "page_count", (12, 12))
CASE = RunCase("py-001", "boundary-condition", "python", LABEL)
OTHER_CASE = RunCase("py-003", "state-invariant", "python", LABEL)

GOOD = Finding("pagination.py", "page_count", 12, 12, "page-count-minimal", "defect", "source")
SEPARATES = {
    "faulty": ReproResult("violated", "page-count-minimal"),
    "correct": ReproResult("holds", None),
}


def both(outcome: str) -> dict[str, ReproResult]:
    return {version: ReproResult(outcome, None) for version in ("faulty", "correct")}


def recorded(
    finding_id: str,
    finding: Finding = GOOD,
    results: Mapping[str, ReproResult] | None = SEPARATES,
) -> RecordedFinding:
    return RecordedFinding(finding_id, finding, results)


def run_record(
    findings: Mapping[tuple[str, int], Sequence[RecordedFinding]],
    *,
    failed: Sequence[tuple[str, int]] = (),
    cases: Sequence[RunCase] = (CASE,),
) -> RunRecord:
    """Three repeats of every case; `findings` belong to the first case."""
    sessions = tuple(
        Session(
            case_id=case.case_id,
            version=version,
            repeat=repeat,
            reason="timeout" if case == cases[0] and (version, repeat) in failed else None,
            duration_ms=100,
            usage=Usage(10, 0.5),
            findings=tuple(findings.get((version, repeat), ())) if case == cases[0] else (),
        )
        for case in cases
        for version in ("faulty", "correct")
        for repeat in (1, 2, 3)
    )
    return RunRecord(
        run_id="run-1",
        started_at=NOW,
        seed=1,
        corpus_version="1.0.0",
        split="calibration",
        manifest_sha256="a" * 64,
        cases=tuple(cases),
        reviewer=AGENT,
        repeats=3,
        sessions=sessions,
    )


def decisions(record: RunRecord, **verdicts: str) -> Adjudications:
    return Adjudications(
        record.run_id,
        record.sha256,
        tuple(
            Decision(name, verdict.replace("_", "-"), "lotsmanova", "2026-12-28", "checked")
            for name, verdict in verdicts.items()
        ),
    )


def score(record: RunRecord, **verdicts: str) -> dict[str, object]:
    report = score_run(record, decisions(record, **verdicts), NOW)
    assert parse_report(render_report(report)) == report
    return dict(report)


def part(report: Mapping[str, object], *keys: str) -> object:
    value: object = report
    for key in keys:
        value = cast(Mapping[str, object], value)[key]
    return value


def open_reasons(report: Mapping[str, object]) -> list[object]:
    entries = cast(list[Mapping[str, object]], part(report, "adjudication", "open"))
    return [entry["reason"] for entry in entries]


def test_a_repro_that_separates_the_versions_confirms_the_defect() -> None:
    report = score(run_record({("faulty", 1): [recorded("f1")], ("faulty", 3): [recorded("f3")]}))

    assert part(report, "metrics", "recall") == {
        "per_repeat": [
            {"numerator": 1, "denominator": 1, "value": 1.0},
            {"numerator": 0, "denominator": 1, "value": 0.0},
            {"numerator": 1, "denominator": 1, "value": 1.0},
        ],
        "median": 1.0,
        "min": 0.0,
        "max": 1.0,
    }
    assert part(report, "detected") == {"cases": ["py-001"], "categories": ["boundary-condition"]}
    assert part(report, "adjudication", "status") == "complete"


@pytest.mark.parametrize(
    ("finding", "results", "reason"),
    [
        (replace(GOOD, repro=None), None, "repro-missing"),
        (replace(GOOD, invariant_id="page-items-disjoint"), SEPARATES, "structural-mismatch"),
        (replace(GOOD, file="other.py"), SEPARATES, "structural-mismatch"),
        (replace(GOOD, symbol="page_items", line_start=20, line_end=22), SEPARATES,
         "structural-mismatch"),
        (GOOD, both("timeout"), "repro-timeout"),
        (GOOD, both("network"), "repro-network"),
        (GOOD, both("error"), "repro-error"),
        (GOOD, both("holds"), "repro-not-discriminating"),
        (GOOD, {**SEPARATES, "correct": ReproResult("violated", "page-count-minimal")},
         "repro-not-discriminating"),
        (GOOD, {**SEPARATES, "faulty": ReproResult("violated", "page-items-disjoint")},
         "repro-not-discriminating"),
    ],
)
def test_everything_else_waits_for_a_human(
    finding: Finding, results: Mapping[str, ReproResult] | None, reason: str
) -> None:
    report = score(run_record({("faulty", 1): [recorded("f1", finding, results)]}))

    assert open_reasons(report) == [reason]
    assert part(report, "findings", "confirmed_tp") == 0
    assert part(report, "findings", "confirmed_fp") == 0
    assert part(report, "adjudication", "status") == "pending"


@pytest.mark.parametrize(
    "finding",
    [
        replace(GOOD, symbol=None),
        replace(GOOD, symbol="other", line_start=10, line_end=12),
        replace(GOOD, symbol="pagination.page_count()", line_start=1, line_end=1),
    ],
)
def test_the_symbol_or_the_lines_locate_the_defect(finding: Finding) -> None:
    report = score(run_record({("faulty", 1): [recorded("f1", finding)]}))

    assert part(report, "findings", "confirmed_tp") == 1


def test_a_finding_on_the_fixed_version_is_never_a_false_positive_by_itself() -> None:
    record = run_record({("correct", 2): [recorded("c1")]})

    assert open_reasons(score(record)) == ["correct-version"]
    assert part(score(record), "metrics", "fp_rate", "max") == 0.0
    rejected = score(record, c1="confirmed_FP")
    assert part(rejected, "metrics", "fp_rate", "max") == 1.0
    assert part(rejected, "metrics", "precision", "median") == 0.0
    side = score(record, c1="other_valid_finding")
    assert part(side, "findings", "other_valid") == 1
    assert part(side, "metrics", "fp_rate", "max") == 0.0
    # No finding with a verdict: the precision is unknown, not 0 or 1.
    assert part(side, "metrics", "precision", "median") is None


def test_duplicates_in_one_session_count_once_and_keep_the_repro() -> None:
    without = recorded("f1", replace(GOOD, repro=None), None)
    record = run_record({("faulty", 1): [without, recorded("f2"), recorded("f3")]})

    report = score(record)

    assert part(report, "findings", "reported") == 3
    assert part(report, "findings", "duplicates") == 2
    assert part(report, "findings", "confirmed_tp") == 1


def test_one_defect_under_several_line_ranges_counts_once() -> None:
    ranges = [(12, 12), (11, 12), (12, 13), (10, 14), (1, 40)]
    found = [
        recorded(f"f{index}", replace(GOOD, symbol=None, line_start=start, line_end=end))
        for index, (start, end) in enumerate(ranges)
    ]
    named = recorded("named", replace(GOOD, line_start=1, line_end=1, repro=None), None)
    wrong = recorded("wrong", replace(GOOD, symbol=None, line_start=30, line_end=31), both("holds"))
    record = run_record({("faulty", 1): [named, *found, wrong]})

    report = score(record, wrong="confirmed_FP")

    assert part(report, "findings", "duplicates") == 5
    assert part(report, "findings", "confirmed_tp") == 1
    assert part(report, "metrics", "precision", "median") == 0.5


def test_an_incomplete_session_is_not_a_missed_defect() -> None:
    report = score(run_record({("faulty", 1): [recorded("f1")]}, failed=[("faulty", 2)]))

    assert report["incomplete_runs"] == 1
    assert report["incomplete_details"] == [
        {"case_id": "py-001", "version": "faulty", "repeat": 2, "reason": "timeout"}
    ]
    per_repeat = cast(list[object], part(report, "metrics", "recall", "per_repeat"))
    assert per_repeat[1] == {"numerator": 0, "denominator": 0, "value": None}


def test_categories_and_the_macro_average() -> None:
    record = run_record(
        {("faulty", repeat): [recorded(f"f{repeat}")] for repeat in (1, 2, 3)},
        cases=(CASE, OTHER_CASE),
    )

    report = score(record)

    assert part(report, "categories", "boundary-condition", "recall", "median") == 1.0
    assert part(report, "categories", "state-invariant", "recall", "median") == 0.0
    assert part(report, "macro_average", "recall") == {"value": 0.5, "categories": 2}
    assert part(report, "macro_average", "precision") == {"value": 1.0, "categories": 1}


def test_the_advice_of_the_adjudicator_changes_no_metric() -> None:
    record = run_record({("correct", 1): [recorded("c1")]})
    advised = replace(
        record,
        adjudicator=replace(AGENT, model="model-b"),
        advice=(Advice("c1", "confirmed-FP", "looks wrong"),),
    )

    plain, with_advice = score(record), score(advised)

    assert with_advice["metrics"] == plain["metrics"]
    assert part(with_advice, "layers", "advisory", "confirmed-FP") == 1
    assert open_reasons(with_advice) == ["correct-version"]


def test_the_usage_is_unknown_when_one_session_did_not_report_it() -> None:
    record = run_record({})
    silent = replace(record.sessions[0], usage=Usage())

    assert score(record)["usage"] == {"duration_ms": 600, "tokens": 60, "cost_usd": 3.0}
    assert part(
        score(replace(record, sessions=(silent, *record.sessions[1:]))), "usage", "tokens"
    ) is None


def test_the_comparison_fingerprint_ignores_the_reviewer_only() -> None:
    record = run_record({})
    variant = replace(record, reviewer=replace(AGENT, label="variant", model="model-c"))
    larger = replace(record, reviewer=replace(AGENT, budget={"timeout_seconds": 90}))

    base = score(record)["comparison_fingerprint"]
    assert score(variant)["comparison_fingerprint"] == base
    assert score(larger)["comparison_fingerprint"] != base


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"run_sha256": "b" * 64}, "another run"),
        ({"run_id": "run-2"}, "another run"),
        ({"decisions": (Decision("zz", "confirmed-FP", "a", "2026-12-28", "r"),)}, "unknown"),
        (
            {"decisions": (Decision("f1", "confirmed-FP", "a", "2026-12-28", "r"),) * 2},
            "twice",
        ),
        ({"decisions": (Decision("c1", "confirmed-TP", "a", "2026-12-28", "r"),)}, "no defect"),
    ],
)
def test_decisions_that_do_not_fit_the_run_are_refused(
    change: dict[str, object], message: str
) -> None:
    record = run_record({("faulty", 1): [recorded("f1")], ("correct", 1): [recorded("c1")]})
    data = {**decisions(record).__dict__, **change}
    adjudications = Adjudications(
        cast(str, data["run_id"]),
        cast(str, data["run_sha256"]),
        cast(tuple[Decision, ...], data["decisions"]),
    )

    with pytest.raises(AdjudicationError, match=message):
        score_run(record, adjudications, NOW)


def spoil_schema(report: dict[str, object]) -> None:
    report["schema"] = "stage-evidence.v1"


def spoil_key(report: dict[str, object]) -> None:
    report["verdict"] = "pass"


def spoil_median(report: dict[str, object]) -> None:
    cast(dict[str, object], part(report, "metrics", "recall"))["median"] = 0.5


def spoil_incomplete(report: dict[str, object]) -> None:
    report["incomplete_runs"] = 4


def spoil_counts(report: dict[str, object]) -> None:
    cast(dict[str, object], report["findings"])["confirmed_tp"] = 9


@pytest.mark.parametrize(
    "spoil", [spoil_schema, spoil_key, spoil_median, spoil_incomplete, spoil_counts]
)
def test_the_report_parser_is_strict(spoil: object) -> None:
    report = score(run_record({("faulty", 1): [recorded("f1")]}))
    copy = json.loads(json.dumps(report))
    assert callable(spoil)
    spoil(copy)

    with pytest.raises(FieldError):
        parse_report(json.dumps(copy))


def test_score_counts_the_decisions_of_a_human(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record = run_record({("correct", 1): [recorded("c1")]})
    cli.write_run(tmp_path / "run-1", record, NOW)
    empty = parse_adjudications((tmp_path / "run-1" / "adjudications.json").read_text(encoding="utf-8"))
    assert (empty.run_sha256, empty.decisions) == (record.sha256, ())
    first = parse_report((tmp_path / "run-1" / "report.json").read_text(encoding="utf-8"))
    assert part(first, "adjudication", "status") == "pending"

    decided = decisions(record, c1="confirmed_FP")
    (tmp_path / "run-1" / "adjudications.json").write_text(decided.text(), encoding="utf-8")
    assert cli.main(["score", "--run-dir", str(tmp_path / "run-1")]) == 0

    second = parse_report((tmp_path / "run-1" / "report.json").read_text(encoding="utf-8"))
    assert part(second, "adjudication", "status") == "complete"
    assert part(second, "adjudication", "sha256") == decided.sha256
    assert part(second, "findings", "confirmed_fp") == 1
    assert "complete" in capsys.readouterr().out


def test_a_report_never_goes_to_the_qa_artifacts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record = run_record({})
    directory = tmp_path / "qa-artifacts" / "run-1"

    with pytest.raises(cli.UsageError, match="qa-artifacts"):
        cli.write_run(directory, record, NOW)
    assert not directory.exists()
    assert cli.main(["score", "--run-dir", str(directory)]) == 2
    assert "qa-artifacts" in capsys.readouterr().err


def test_the_adr_names_every_key_of_the_report() -> None:
    adr = (ROOT / "docs" / "adr" / "0055-review-benchmark-protocol.md").read_text(encoding="utf-8")
    table = adr.split("<!-- report-keys -->")[1]
    keys = {line.split("`")[1] for line in table.splitlines() if line.startswith("| `")}

    assert "**Статус: ACCEPTED" in adr
    assert keys == DOCUMENT_KEYS
