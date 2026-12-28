"""The `mutation-report.v1` document: deterministic rendering and a strict parser (ADR 0054).

The report holds no time, duration or cache-hit flag, so a repeated run renders the same bytes.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from ...errors import HarnessError
from .model import CATEGORIES, COMPLETENESS, MODES, OUTCOMES, REASON_NO_MUTANTS, RESULTS
from .planner import CategoryCounter
from .scoring import DECIDED

SCHEMA = "mutation-report.v1"
DOCUMENT_KEYS = frozenset(
    {
        "schema",
        "tool",
        "tool_version",
        "runtime",
        "image_digest",
        "environment_fingerprint",
        "mode",
        "diagnostic",
        "scope",
        "categories",
        "mutants",
        "not_executed",
        "counts",
        "denominator",
        "score",
        "min_score",
        "result",
        "reason",
        "completeness",
        "comparison_fingerprint",
        "waivers",
    }
)
MUTANT_KEYS = frozenset(
    {
        "mutant_fingerprint",
        "file",
        "line",
        "col",
        "symbol",
        "category",
        "operator_id",
        "diff",
        "outcome",
        "original_outcome",
        "candidate_tests",
        "waiver",
    }
)
_SHA256 = re.compile(r"[0-9a-f]{64}")


class MutationReportError(HarnessError):
    """A document breaks the `mutation-report.v1` schema."""


def render(document: Mapping[str, object]) -> str:
    """The canonical text of a report document: sorted keys, two-space indent, final newline."""
    return json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _refuse(where: str, problem: str) -> MutationReportError:
    return MutationReportError(
        f"{where}: {problem}",
        remedy="write the document exactly as mutation-report.v1 describes it (ADR 0054)",
    )


def _object(value: object, where: str, keys: frozenset[str]) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise _refuse(where, "must be an object")
    missing = sorted(keys - set(value))
    unknown = sorted(set(value) - keys)
    if missing or unknown:
        raise _refuse(
            where,
            "must have exactly the keys "
            + ", ".join(sorted(keys))
            + (f"; missing: {', '.join(missing)}" if missing else "")
            + (f"; unknown: {', '.join(unknown)}" if unknown else ""),
        )
    return cast(Mapping[str, object], value)


def _list(value: object, where: str) -> list[object]:
    if not isinstance(value, list):
        raise _refuse(where, "must be a list")
    return cast(list[object], value)


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise _refuse(where, "must be a non-empty string")
    return value


def _texts(value: object, where: str) -> tuple[str, ...]:
    return tuple(_text(item, f"{where}[]") for item in _list(value, where))


def _member(value: object, where: str, allowed: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise _refuse(where, f"must be one of: {', '.join(allowed)}")
    return value


def _digest(value: object, where: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise _refuse(where, "must be a lower-case sha256 hex digest")
    return value


def _digests(value: object, where: str) -> tuple[str, ...]:
    return tuple(_digest(item, f"{where}[]") for item in _list(value, where))


def _count(value: object, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _refuse(where, "must be a non-negative integer")
    return value


def _ratio(value: object, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 1:
        raise _refuse(where, "must be a number from 0 to 1")
    return float(value)


@dataclass(frozen=True)
class WaiverMark:
    """Who approved the waiver that turned a survived mutant into `equivalent`."""

    approved_by: str
    approved_at: str


@dataclass(frozen=True)
class MutantRecord:
    """One sampled and executed mutant of the report."""

    mutant_fingerprint: str
    file: str
    line: int
    col: int
    symbol: str
    category: str
    operator_id: str
    diff: str
    outcome: str
    original_outcome: str | None
    candidate_tests: tuple[str, ...]
    waiver: WaiverMark | None

    @classmethod
    def from_json(cls, value: object, where: str) -> MutantRecord:
        """Validate one mutant record."""
        data = _object(value, where, MUTANT_KEYS)
        original = data["original_outcome"]
        if original is not None and original != "survived":
            raise _refuse(f"{where}.original_outcome", "must be null or survived")
        waiver: WaiverMark | None = None
        if data["waiver"] is not None:
            mark = _object(
                data["waiver"], f"{where}.waiver", frozenset({"approved_by", "approved_at"})
            )
            waiver = WaiverMark(
                _text(mark["approved_by"], f"{where}.waiver.approved_by"),
                _text(mark["approved_at"], f"{where}.waiver.approved_at"),
            )
        record = cls(
            mutant_fingerprint=_digest(
                data["mutant_fingerprint"], f"{where}.mutant_fingerprint"
            ),
            file=_text(data["file"], f"{where}.file"),
            line=_count(data["line"], f"{where}.line"),
            col=_count(data["col"], f"{where}.col"),
            symbol=_text(data["symbol"], f"{where}.symbol"),
            category=_member(data["category"], f"{where}.category", CATEGORIES),
            operator_id=_text(data["operator_id"], f"{where}.operator_id"),
            diff=_text(data["diff"], f"{where}.diff"),
            outcome=_member(data["outcome"], f"{where}.outcome", OUTCOMES),
            original_outcome=None if original is None else "survived",
            candidate_tests=_texts(data["candidate_tests"], f"{where}.candidate_tests"),
            waiver=waiver,
        )
        if (record.waiver is None) != (record.original_outcome is None) or (
            record.waiver is not None and record.outcome != "equivalent"
        ):
            raise _refuse(
                where, "a waiver turns survived into equivalent and keeps original_outcome"
            )
        return record

    def to_json(self) -> dict[str, object]:
        """The JSON form of the record."""
        return {
            "mutant_fingerprint": self.mutant_fingerprint,
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "symbol": self.symbol,
            "category": self.category,
            "operator_id": self.operator_id,
            "diff": self.diff,
            "outcome": self.outcome,
            "original_outcome": self.original_outcome,
            "candidate_tests": list(self.candidate_tests),
            "waiver": None
            if self.waiver is None
            else {
                "approved_by": self.waiver.approved_by,
                "approved_at": self.waiver.approved_at,
            },
        }


@dataclass(frozen=True)
class MutationReport:
    """A parsed `mutation-report.v1` document."""

    tool: str
    tool_version: str
    runtime_name: str
    runtime_version: str
    image_digest: str | None
    environment_fingerprint: str
    mode: str
    diagnostic: bool
    scope_files: tuple[str, ...]
    scope_excluded: tuple[tuple[str, str], ...]
    categories: tuple[CategoryCounter, ...]
    mutants: tuple[MutantRecord, ...]
    not_executed: tuple[str, ...]
    counts: dict[str, int]
    denominator: int
    score: float | None
    min_score: float
    result: str
    reason: str | None
    completeness: str
    comparison_fingerprint: str
    waivers_applied: tuple[str, ...]
    waivers_stale: tuple[str, ...]

    def to_json(self) -> dict[str, object]:
        """The JSON document; `render(report.to_json())` reproduces the parsed text."""
        return {
            "schema": SCHEMA,
            "tool": self.tool,
            "tool_version": self.tool_version,
            "runtime": {"name": self.runtime_name, "version": self.runtime_version},
            "image_digest": self.image_digest,
            "environment_fingerprint": self.environment_fingerprint,
            "mode": self.mode,
            "diagnostic": self.diagnostic,
            "scope": {
                "files": list(self.scope_files),
                "excluded": [
                    {"path": path, "reason": reason} for path, reason in self.scope_excluded
                ],
            },
            "categories": [
                {
                    "category": item.category,
                    "available": item.available,
                    "selected": item.selected,
                    "executed": item.executed,
                }
                for item in self.categories
            ],
            "mutants": [item.to_json() for item in self.mutants],
            "not_executed": list(self.not_executed),
            "counts": {outcome: self.counts[outcome] for outcome in OUTCOMES},
            "denominator": self.denominator,
            "score": self.score,
            "min_score": self.min_score,
            "result": self.result,
            "reason": self.reason,
            "completeness": self.completeness,
            "comparison_fingerprint": self.comparison_fingerprint,
            "waivers": {
                "applied": list(self.waivers_applied),
                "stale": list(self.waivers_stale),
            },
        }


def _category(value: object, where: str) -> CategoryCounter:
    data = _object(
        value, where, frozenset({"category", "available", "selected", "executed"})
    )
    return CategoryCounter(
        _member(data["category"], f"{where}.category", CATEGORIES),
        _count(data["available"], f"{where}.available"),
        _count(data["selected"], f"{where}.selected"),
        _count(data["executed"], f"{where}.executed"),
    )


def parse(text: str) -> MutationReport:
    """Validate a `mutation-report.v1` text: exact keys, closed vocabularies, digests, the score."""
    try:
        value: object = json.loads(text)
    except json.JSONDecodeError as exc:
        raise _refuse("report", f"is not JSON: {exc}") from exc
    data = _object(value, "report", DOCUMENT_KEYS)
    if data["schema"] != SCHEMA:
        raise _refuse("report.schema", f"must be {SCHEMA}")
    runtime = _object(data["runtime"], "report.runtime", frozenset({"name", "version"}))
    scope = _object(data["scope"], "report.scope", frozenset({"files", "excluded"}))
    excluded = tuple(
        (
            _text(item["path"], "report.scope.excluded[].path"),
            _text(item["reason"], "report.scope.excluded[].reason"),
        )
        for item in (
            _object(entry, "report.scope.excluded[]", frozenset({"path", "reason"}))
            for entry in _list(scope["excluded"], "report.scope.excluded")
        )
    )
    counts_data = _object(data["counts"], "report.counts", frozenset(OUTCOMES))
    counts = {
        outcome: _count(counts_data[outcome], f"report.counts.{outcome}")
        for outcome in OUTCOMES
    }
    denominator = _count(data["denominator"], "report.denominator")
    if denominator != sum(counts[outcome] for outcome in DECIDED):
        raise _refuse("report.denominator", "must equal killed + survived + no_coverage")
    score = None if data["score"] is None else _ratio(data["score"], "report.score")
    result = _member(data["result"], "report.result", RESULTS)
    reason = data["reason"]
    if (denominator == 0) != (score is None) or (denominator == 0) != (
        result == "not_run" and reason == REASON_NO_MUTANTS
    ):
        raise _refuse(
            "report.score",
            "a zero denominator is exactly score null, result not_run and reason "
            f"{REASON_NO_MUTANTS}",
        )
    if reason is not None and reason != REASON_NO_MUTANTS:
        raise _refuse("report.reason", f"must be null or {REASON_NO_MUTANTS}")
    diagnostic = data["diagnostic"]
    if not isinstance(diagnostic, bool):
        raise _refuse("report.diagnostic", "must be a boolean")
    waivers = _object(data["waivers"], "report.waivers", frozenset({"applied", "stale"}))
    return MutationReport(
        tool=_text(data["tool"], "report.tool"),
        tool_version=_text(data["tool_version"], "report.tool_version"),
        runtime_name=_text(runtime["name"], "report.runtime.name"),
        runtime_version=_text(runtime["version"], "report.runtime.version"),
        image_digest=None
        if data["image_digest"] is None
        else _digest(data["image_digest"], "report.image_digest"),
        environment_fingerprint=_digest(
            data["environment_fingerprint"], "report.environment_fingerprint"
        ),
        mode=_member(data["mode"], "report.mode", MODES),
        diagnostic=diagnostic,
        scope_files=_texts(scope["files"], "report.scope.files"),
        scope_excluded=excluded,
        categories=tuple(
            _category(item, "report.categories[]")
            for item in _list(data["categories"], "report.categories")
        ),
        mutants=tuple(
            MutantRecord.from_json(item, "report.mutants[]")
            for item in _list(data["mutants"], "report.mutants")
        ),
        not_executed=_digests(data["not_executed"], "report.not_executed"),
        counts=counts,
        denominator=denominator,
        score=score,
        min_score=_ratio(data["min_score"], "report.min_score"),
        result=result,
        reason=None if reason is None else REASON_NO_MUTANTS,
        completeness=_member(data["completeness"], "report.completeness", COMPLETENESS),
        comparison_fingerprint=_digest(
            data["comparison_fingerprint"], "report.comparison_fingerprint"
        ),
        waivers_applied=_digests(waivers["applied"], "report.waivers.applied"),
        waivers_stale=_digests(waivers["stale"], "report.waivers.stale"),
    )
