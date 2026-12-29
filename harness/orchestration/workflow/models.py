"""Typed domain dataclasses shared across workflow modules (auto_policy, context_package, history, reports, risk).

Leaf module: depends only on stdlib and ``core.utils.JsonObject``, so every workflow layer may
import it without forming a cycle.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from harness.orchestration.core.utils import JsonObject


@dataclass(frozen=True)
class PlanCheckRow:
    """Typed view of one verification-plan check row extracted from a completion report."""

    stage_id: str
    kind: str
    command: str
    result: str
    evidence: str

    def to_evidence_dict(self) -> JsonObject:
        return {
            "stage_id": self.stage_id,
            "kind": self.kind,
            "command": self.command,
            "evidence": self.evidence,
        }

    def to_dict(self) -> JsonObject:
        return {
            "stage_id": self.stage_id,
            "kind": self.kind,
            "command": self.command,
            "result": self.result,
            "evidence": self.evidence,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, object]) -> PlanCheckRow:
        return cls(
            stage_id=str(raw.get("stage_id", "")),
            kind=str(raw.get("kind", "")),
            command=str(raw.get("command", "")),
            result=str(raw.get("result", "")),
            evidence=str(raw.get("evidence", "")),
        )


@dataclass(frozen=True)
class ContextPackageSummaryView:
    """Typed summary of a registered Context Package stored in a dispatch brief."""

    context_package_id: str
    role: str
    base_commit: str
    candidate_commit: str
    estimated_tokens: int
    starting_files: tuple[str, ...] = ()
    related_tests: tuple[str, ...] = ()

    def to_dict(self) -> JsonObject:
        return {
            "context_package_id": self.context_package_id,
            "role": self.role,
            "base_commit": self.base_commit,
            "candidate_commit": self.candidate_commit,
            "estimated_tokens": self.estimated_tokens,
            "starting_files": list(self.starting_files),
            "related_tests": list(self.related_tests),
        }

    @classmethod
    def from_package(cls, package: Mapping[str, object]) -> ContextPackageSummaryView:
        starting = package.get("starting_files")
        starting_paths = tuple(
            str(item["path"])
            for item in (starting if isinstance(starting, list) else [])
            if isinstance(item, Mapping) and isinstance(item.get("path"), str)
        )
        related = package.get("related_tests")
        related_paths = tuple(
            str(item) for item in (related if isinstance(related, list) else [])
        )
        tokens = package.get("estimated_tokens")
        return cls(
            context_package_id=str(package.get("context_package_id", "")),
            role=str(package.get("role", "")),
            base_commit=str(package.get("base_commit", "")),
            candidate_commit=str(package.get("candidate_commit", "")),
            estimated_tokens=tokens if isinstance(tokens, int) else 0,
            starting_files=starting_paths,
            related_tests=related_paths,
        )


@dataclass(frozen=True)
class RiskAssessmentSummary:
    """Typed domain view of a persisted risk assessment record."""

    risk_assessment_id: str
    batch_id: str
    base_commit: str
    candidate_commit: str
    risk_level: str
    review_scope: tuple[str, ...] = ()
    triggers: tuple[str, ...] = ()

    def to_dict(self) -> JsonObject:
        return {
            "risk_assessment_id": self.risk_assessment_id,
            "batch_id": self.batch_id,
            "base_commit": self.base_commit,
            "candidate_commit": self.candidate_commit,
            "risk_level": self.risk_level,
            "review_scope": list(self.review_scope),
            "triggers": list(self.triggers),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, object]) -> RiskAssessmentSummary:
        scope = raw.get("review_scope")
        triggers = raw.get("triggers")
        return cls(
            risk_assessment_id=str(raw.get("risk_assessment_id", "")),
            batch_id=str(raw.get("batch_id", "")),
            base_commit=str(raw.get("base_commit", "")),
            candidate_commit=str(raw.get("candidate_commit", "")),
            risk_level=str(raw.get("risk_level", "")),
            review_scope=tuple(str(item) for item in scope)
            if isinstance(scope, list)
            else (),
            triggers=tuple(str(item) for item in triggers)
            if isinstance(triggers, list)
            else (),
        )


@dataclass(frozen=True)
class DispatchHistoryEntry:
    """Typed view of one dispatch entry recorded inside a batch's ``dispatches`` list."""

    dispatch_id: str
    role: str
    purpose: str
    state: str
    brief_sha256: str | None = None
    report: str | None = None
    report_sha256: str | None = None
    outcome: str | None = None
    decision: str | None = None

    @classmethod
    def from_dict(cls, raw: Mapping[str, object]) -> DispatchHistoryEntry:
        return cls(
            dispatch_id=str(raw.get("dispatch_id", "")),
            role=str(raw.get("role", "")),
            purpose=str(raw.get("purpose", "")),
            state=str(raw.get("state", "")),
            brief_sha256=str(raw["brief_sha256"])
            if isinstance(raw.get("brief_sha256"), str)
            else None,
            report=str(raw["report"]) if isinstance(raw.get("report"), str) else None,
            report_sha256=str(raw["report_sha256"])
            if isinstance(raw.get("report_sha256"), str)
            else None,
            outcome=str(raw["outcome"])
            if isinstance(raw.get("outcome"), str)
            else None,
            decision=str(raw["decision"])
            if isinstance(raw.get("decision"), str)
            else None,
        )


@dataclass(frozen=True)
class ReportSubmissionSummary:
    """Typed summary of a recorded completion report returned across report/completion layers."""

    batch_id: str
    dispatch_id: str
    role: str
    outcome: str
    report_path: str
    report_sha256: str
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> JsonObject:
        return {
            "batch_id": self.batch_id,
            "dispatch_id": self.dispatch_id,
            "role": self.role,
            "outcome": self.outcome,
            "report": self.report_path,
            "report_sha256": self.report_sha256,
            "warnings": list(self.warnings),
        }
