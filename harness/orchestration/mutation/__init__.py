"""Mutation testing core: sampling, fingerprints, scoring and the `mutation-report.v1` format.

The package depends on no ledger, CLI or project configuration (ADR 0054); this module only
re-exports the public names.
"""

from __future__ import annotations

from .engine import MutationRun, run_mutation
from .fingerprint import (
    canonical_json,
    comparison_fingerprint,
    default_environment_fingerprint,
    ensure_comparable,
    mutant_fingerprint,
    score_delta,
)
from .model import (
    CATEGORIES,
    MODES,
    OUTCOMES,
    AdapterIdentity,
    MutantCandidate,
    MutantResult,
    MutationBaselineError,
    MutationComparisonError,
    MutationError,
    MutationPolicy,
    MutationToolError,
    policy_from_mapping,
)
from .planner import CategoryCounter, SamplingPlan, plan_mutants
from .registry import (
    AdapterRuntime,
    ExecutionLimits,
    ExecutionResult,
    MutationAdapter,
    adapter_for,
    register_adapter,
    select_adapter,
)
from .report import MutationReport, MutationReportError, parse, render
from .scoring import Score, score_outcomes
from .waivers import Waiver, WaiverOutcome, apply_waivers, load_waivers

__all__ = [
    "CATEGORIES",
    "MODES",
    "OUTCOMES",
    "AdapterIdentity",
    "AdapterRuntime",
    "CategoryCounter",
    "ExecutionLimits",
    "ExecutionResult",
    "MutantCandidate",
    "MutantResult",
    "MutationAdapter",
    "MutationBaselineError",
    "MutationComparisonError",
    "MutationError",
    "MutationPolicy",
    "MutationReport",
    "MutationReportError",
    "MutationRun",
    "MutationToolError",
    "SamplingPlan",
    "Score",
    "Waiver",
    "WaiverOutcome",
    "adapter_for",
    "apply_waivers",
    "canonical_json",
    "comparison_fingerprint",
    "default_environment_fingerprint",
    "ensure_comparable",
    "load_waivers",
    "mutant_fingerprint",
    "parse",
    "plan_mutants",
    "policy_from_mapping",
    "register_adapter",
    "render",
    "run_mutation",
    "score_delta",
    "score_outcomes",
    "select_adapter",
]
