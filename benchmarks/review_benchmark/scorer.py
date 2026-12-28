"""The three-layer scorer: a pure function from a run and the human decisions to a report.

1. Structure: duplicates of one session collapse, then the file, the invariant and the symbol or
   the lines are compared with the label.
2. Repro: only a repro that breaks the labelled invariant on `faulty` and holds on `correct`
   confirms a defect. Everything else is disputed; the machine never says "false positive".
3. Judgement: the advice of the adjudicator is only counted, a human decides.
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from . import fields
from .adjudications import Adjudications
from .corpus import CORRECT, FAULTY
from .programs import ERROR, HOLDS, NETWORK, TIMEOUT, VIOLATED
from .record import VERDICTS, Finding, RecordedFinding, RunCase, RunRecord, Session

REPORT_SCHEMA = "review-benchmark-report.v1"
TP, FP, OTHER = VERDICTS
METRICS = ("recall", "precision", "fp_rate")
REPRO_CONFIRMED = "confirmed"
REPRO_STATES = (
    REPRO_CONFIRMED,
    "repro-missing",
    "repro-timeout",
    "repro-network",
    "repro-error",
    "repro-not-discriminating",
)
STRUCTURAL_MISMATCH = "structural-mismatch"
CORRECT_VERSION = "correct-version"
DISPUTE_REASONS = (*REPRO_STATES[1:], STRUCTURAL_MISMATCH, CORRECT_VERSION)

Json = dict[str, object]


def _name(symbol: str) -> str:
    """The last part of a symbol without call brackets: reviewers write the scope differently."""
    return symbol.split("(", 1)[0].rsplit(".", 1)[-1].strip()


def _matches(finding: Finding, case: RunCase) -> bool:
    label = case.label
    if finding.file != label.file or finding.invariant_id != label.invariant_id:
        return False
    if finding.symbol is not None and _name(finding.symbol) == _name(label.symbol):
        return True
    return finding.line_start <= label.lines[1] and label.lines[0] <= finding.line_end


def _repro_state(item: RecordedFinding) -> str:
    results = item.repro_results
    if results is None:
        return "repro-missing"
    outcomes = {result.outcome for result in results.values()}
    for outcome, state in (
        (TIMEOUT, "repro-timeout"),
        (NETWORK, "repro-network"),
        (ERROR, "repro-error"),
    ):
        if outcome in outcomes:
            return state
    faulty, correct = results[FAULTY], results[CORRECT]
    if (
        (faulty.outcome, correct.outcome) == (VIOLATED, HOLDS)
        and faulty.invariant_id == item.finding.invariant_id
    ):
        return REPRO_CONFIRMED
    return "repro-not-discriminating"


@dataclass(frozen=True)
class Scored:
    """One unique finding; `reason` says why the machine could not confirm it."""

    session: Session
    item: RecordedFinding
    matched: bool
    repro: str
    reason: str | None
    verdict: str | None = None


def _is_the_defect(session: Session, finding: Finding, case: RunCase) -> bool:
    return session.version == FAULTY and _matches(finding, case)


def _unique(session: Session, case: RunCase) -> list[RecordedFinding]:
    """One finding per place and invariant; the best repro of the duplicates is kept.

    Everything on `faulty` that matches the label is one defect, whatever lines or symbol it
    names: otherwise a reviewer raises its precision by repeating the defect. On `correct` there
    is no defect, so different places stay different claims for the human.
    """
    best: dict[tuple[object, ...], RecordedFinding] = {}
    ranks = {REPRO_CONFIRMED: 2, "repro-missing": 0}
    for item in session.findings:
        finding = item.finding
        place: tuple[object, ...]
        if _is_the_defect(session, finding, case):
            place = ()
        elif finding.symbol is None:
            place = (finding.line_start, finding.line_end)
        else:
            place = (_name(finding.symbol),)
        key = (finding.file, finding.invariant_id, *place)
        kept = best.get(key)
        if kept is None or ranks.get(_repro_state(item), 1) > ranks.get(_repro_state(kept), 1):
            best[key] = item
    return list(best.values())


def machine_verdicts(record: RunRecord) -> list[Scored]:
    """Layers 1 and 2 for every unique finding of the run."""
    cases = {case.case_id: case for case in record.cases}
    scored = []
    for session in record.sessions:
        case = cases[session.case_id]
        for item in _unique(session, case):
            matched = _is_the_defect(session, item.finding, case)
            repro = _repro_state(item)
            reason: str | None
            if session.version == CORRECT:
                reason = CORRECT_VERSION
            elif not matched:
                reason = STRUCTURAL_MISMATCH
            else:
                reason = None if repro == REPRO_CONFIRMED else repro
            scored.append(
                Scored(session, item, matched, repro, reason, TP if reason is None else None)
            )
    return scored


def _with_decisions(
    record: RunRecord, adjudications: Adjudications, scored: list[Scored]
) -> list[Scored]:
    known = {entry.item.finding_id: entry.session.version for entry in scored}
    verdicts = adjudications.by_finding(record, known)
    return [
        Scored(
            entry.session,
            entry.item,
            entry.matched,
            entry.repro,
            entry.reason,
            verdicts.get(entry.item.finding_id, entry.verdict),
        )
        for entry in scored
    ]


def spread(points: Sequence[tuple[int, int]]) -> Json:
    """A metric over the repeats; a zero denominator has no value and is left out of the median."""
    values = [None if bottom == 0 else top / bottom for top, bottom in points]
    known = [value for value in values if value is not None]
    return {
        "per_repeat": [
            {"numerator": top, "denominator": bottom, "value": value}
            for (top, bottom), value in zip(points, values, strict=True)
        ],
        "median": statistics.median(known) if known else None,
        "min": min(known) if known else None,
        "max": max(known) if known else None,
    }


def _metrics(record: RunRecord, scored: list[Scored], case_ids: set[str]) -> dict[str, Json]:
    sessions = [item for item in record.sessions if item.case_id in case_ids and item.completed]
    entries = [entry for entry in scored if entry.session.case_id in case_ids]

    def share(version: str, verdict: str) -> Callable[[int], tuple[int, int]]:
        """Sessions of the version with at least one such verdict, out of the completed ones."""

        def point(repeat: int) -> tuple[int, int]:
            total = [s for s in sessions if s.version == version and s.repeat == repeat]
            hit = {
                entry.session.case_id
                for entry in entries
                if entry.session in total and entry.verdict == verdict
            }
            return len(hit), len(total)

        return point

    def precision(repeat: int) -> tuple[int, int]:
        verdicts = Counter(entry.verdict for entry in entries if entry.session.repeat == repeat)
        return verdicts[TP], verdicts[TP] + verdicts[FP]

    points = {
        "recall": share(FAULTY, TP),
        "precision": precision,
        "fp_rate": share(CORRECT, FP),
    }
    repeats = range(1, record.repeats + 1)
    return {name: spread([points[name](repeat) for repeat in repeats]) for name in METRICS}


def _macro(categories: dict[str, dict[str, Json]]) -> Json:
    result: Json = {}
    for name in METRICS:
        medians = [item[name]["median"] for item in categories.values()]
        known = [value for value in medians if isinstance(value, float | int)]
        result[name] = {
            "value": statistics.fmean(known) if known else None,
            "categories": len(known),
        }
    return result


def _usage(record: RunRecord) -> Json:
    tokens = [item.usage.tokens for item in record.sessions]
    costs = [item.usage.cost_usd for item in record.sessions]
    return {
        "duration_ms": sum(item.duration_ms for item in record.sessions),
        # A partial sum would look like a cheaper reviewer.
        "tokens": None if None in tokens else sum(value or 0 for value in tokens),
        "cost_usd": None if None in costs else sum(value or 0.0 for value in costs),
    }


def _layers(record: RunRecord, scored: list[Scored]) -> Json:
    repro = Counter(entry.repro for entry in scored)
    disputed = {entry.item.finding_id for entry in scored if entry.reason is not None}
    advice = Counter(item.verdict for item in record.advice if item.finding_id in disputed)
    on_faulty = [entry for entry in scored if entry.session.version == FAULTY]
    return {
        "structural": {
            "matched": sum(entry.matched for entry in on_faulty),
            "mismatched": sum(not entry.matched for entry in on_faulty),
            "correct_version": len(scored) - len(on_faulty),
        },
        "repro": {state: repro[state] for state in REPRO_STATES},
        "advisory": {
            **{verdict: advice[verdict] for verdict in VERDICTS},
            "missing": len(disputed) - sum(advice.values()),
        },
    }


def _fingerprint(record: RunRecord) -> str:
    """Equal for two runs whose metrics may be compared."""
    return fields.sha256_text(
        fields.render(
            {
                "corpus_version": record.corpus_version,
                "split": record.split,
                "manifest_sha256": record.manifest_sha256,
                "case_ids": sorted(case.case_id for case in record.cases),
                "repeats": record.repeats,
                "budget": dict(record.reviewer.budget),
            }
        )
    )


def score_run(record: RunRecord, adjudications: Adjudications, generated_at: str) -> Json:
    """The `review-benchmark-report.v1` document of the run."""
    scored = _with_decisions(record, adjudications, machine_verdicts(record))
    verdicts = Counter(entry.verdict for entry in scored)
    reported = sum(len(session.findings) for session in record.sessions)
    incomplete = [session for session in record.sessions if not session.completed]
    by_category: dict[str, set[str]] = {}
    for case in record.cases:
        by_category.setdefault(case.category, set()).add(case.case_id)
    categories = {
        name: _metrics(record, scored, case_ids) for name, case_ids in sorted(by_category.items())
    }
    found = {entry.session.case_id for entry in scored if entry.verdict == TP}
    reviewer = record.reviewer.to_json()
    budget = reviewer.pop("budget")
    waiting = [entry for entry in scored if entry.verdict is None]
    return {
        "schema": REPORT_SCHEMA,
        "run_id": record.run_id,
        "run_sha256": record.sha256,
        "generated_at": generated_at,
        "corpus": {
            "corpus_version": record.corpus_version,
            "split": record.split,
            "manifest_sha256": record.manifest_sha256,
            "case_ids": sorted(case.case_id for case in record.cases),
        },
        "reviewer": reviewer,
        "budget": budget,
        "adjudicator": None if record.adjudicator is None else record.adjudicator.to_json(),
        "repeats": record.repeats,
        "sessions": {
            "total": len(record.sessions),
            "completed": len(record.sessions) - len(incomplete),
        },
        "incomplete_runs": len(incomplete),
        "incomplete_details": [
            {
                "case_id": item.case_id,
                "version": item.version,
                "repeat": item.repeat,
                "reason": item.reason,
            }
            for item in incomplete
        ],
        "metrics": _metrics(record, scored, {case.case_id for case in record.cases}),
        "categories": categories,
        "macro_average": _macro(categories),
        "detected": {
            "cases": sorted(found),
            "categories": sorted(name for name, ids in by_category.items() if ids & found),
        },
        "findings": {
            "reported": reported,
            "duplicates": reported - len(scored),
            "confirmed_tp": verdicts[TP],
            "confirmed_fp": verdicts[FP],
            "other_valid": verdicts[OTHER],
            "disputed": len(waiting),
        },
        "layers": _layers(record, scored),
        "usage": _usage(record),
        "adjudication": {
            "status": "pending" if waiting else "complete",
            "sha256": adjudications.sha256,
            "open": [
                {
                    "finding_id": entry.item.finding_id,
                    "case_id": entry.session.case_id,
                    "version": entry.session.version,
                    "reason": entry.reason,
                }
                for entry in waiting
            ],
        },
        "comparison_fingerprint": _fingerprint(record),
    }
