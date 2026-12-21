"""Offline golden-dataset evaluation for the isolated standards RAG (ADR 0052).

This module intentionally does NOT import `harness.memory.*` or optional ML libraries.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .config import StandardsConfig, StandardsError
from .model import TIER_ORDER
from .rag import StandardsEmbedder, search_standards

GOLDEN_DATASET_SCHEMA_VERSION = 1
DEFAULT_MIN_RECALL_AT_5 = 0.75
DEFAULT_MAX_NOISE_RATIO = 0.50
DEFAULT_EVAL_K_VALUES: tuple[int, ...] = (1, 3, 5)
DEFAULT_GOLDEN_DATASET_PATH = Path("tests/standards/golden_standards.json")


@dataclass(frozen=True)
class GoldenQuery:
    """One labeled query in `tests/standards/golden_standards.json`."""

    query_id: str
    query: str
    category: str
    expected_ids: tuple[str, ...]
    forbidden_ids: tuple[str, ...] = ()
    audience: tuple[str, ...] | None = None
    languages: tuple[str, ...] | None = None
    technologies: tuple[str, ...] | None = None
    scale_profile: str | None = None


@dataclass(frozen=True)
class QueryEvalResult:
    """Evaluation metrics for a single golden query."""

    query_id: str
    category: str
    search_status: str
    engine: str
    returned_ids: tuple[str, ...]
    expected_ids: tuple[str, ...]
    forbidden_hits: tuple[str, ...]
    recall_at_k: dict[int, float]
    noise_ratio: float
    passed: bool

    def to_dict(self) -> dict[str, object]:
        """Serialize single-query evaluation result to a JSON-compatible dictionary."""
        return {
            "id": self.query_id,
            "category": self.category,
            "search_status": self.search_status,
            "engine": self.engine,
            "returned_ids": list(self.returned_ids),
            "expected_ids": list(self.expected_ids),
            "forbidden_hits": list(self.forbidden_hits),
            "recall_at_k": {str(k): round(v, 6) for k, v in self.recall_at_k.items()},
            "noise_ratio": round(self.noise_ratio, 6),
            "passed": self.passed,
        }


@dataclass(frozen=True)
class EvalReport:
    """Aggregated evaluation report and gate decision for standards RAG."""

    dataset_path: str
    total_queries: int
    mean_recall: dict[int, float]
    mean_noise_ratio: float
    forbidden_violations: int
    engines_used: dict[str, int]
    min_recall_at_5: float
    max_noise_ratio: float
    require_vector: bool
    gate_passed: bool
    exit_code: int
    query_results: tuple[QueryEvalResult, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize report to a JSON-compatible dictionary."""
        return {
            "dataset_path": self.dataset_path,
            "total_queries": self.total_queries,
            "mean_recall": {str(k): round(v, 6) for k, v in self.mean_recall.items()},
            "mean_noise_ratio": round(self.mean_noise_ratio, 6),
            "forbidden_violations": self.forbidden_violations,
            "engines_used": dict(sorted(self.engines_used.items())),
            "min_recall_at_5": self.min_recall_at_5,
            "max_noise_ratio": self.max_noise_ratio,
            "require_vector": self.require_vector,
            "gate_passed": self.gate_passed,
            "exit_code": self.exit_code,
            "query_results": [item.to_dict() for item in self.query_results],
        }


def _parse_str_list(
    raw: object,
    *,
    ctx: str,
    field: str,
    required: bool = False,
    non_empty: bool = False,
) -> tuple[str, ...] | None:
    if raw is None:
        if required:
            raise StandardsError(
                f"Invalid golden dataset {ctx}: missing required field {field!r}",
                remedy="fix the golden dataset JSON schema",
            )
        return None
    if not isinstance(raw, list):
        raise StandardsError(
            f"Invalid golden dataset {ctx}: {field!r} must be a list of strings",
            remedy="fix the golden dataset JSON schema",
        )
    if non_empty and not raw:
        raise StandardsError(
            f"Invalid golden dataset {ctx}: {field!r} must not be empty",
            remedy="fix the golden dataset JSON schema",
        )
    values: list[str] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw):
        if not isinstance(item, str) or not item.strip():
            raise StandardsError(
                f"Invalid golden dataset {ctx}: {field}[{idx}] must be a non-empty string",
                remedy="fix the golden dataset JSON schema",
            )
        if item in seen:
            continue
        seen.add(item)
        values.append(item)
    return tuple(values)


def load_golden_dataset(dataset_path: Path) -> tuple[GoldenQuery, ...]:
    """Load and validate an offline golden standards evaluation dataset."""
    try:
        parsed = json.loads(dataset_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise StandardsError(
            f"Cannot read golden dataset {dataset_path}: {exc}",
            remedy="provide a valid JSON file via --dataset",
        ) from exc

    if not isinstance(parsed, dict):
        raise StandardsError(
            f"Invalid golden dataset {dataset_path}: root must be a JSON object",
            remedy="fix the golden dataset JSON schema",
        )
    version = parsed.get("schema_version")
    if (
        not isinstance(version, int)
        or isinstance(version, bool)
        or version != GOLDEN_DATASET_SCHEMA_VERSION
    ):
        raise StandardsError(
            f"Unsupported golden dataset schema_version={version!r}; "
            f"expected {GOLDEN_DATASET_SCHEMA_VERSION}",
            remedy=f"set schema_version to {GOLDEN_DATASET_SCHEMA_VERSION}",
        )
    raw_queries = parsed.get("queries")
    if not isinstance(raw_queries, list) or not raw_queries:
        raise StandardsError(
            f"Invalid golden dataset {dataset_path}: 'queries' must be a non-empty list",
            remedy="add at least one labeled query to the dataset",
        )

    queries: list[GoldenQuery] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw_queries):
        ctx = f"{dataset_path} queries[{idx}]"
        if not isinstance(entry, dict):
            raise StandardsError(
                f"Invalid golden dataset {ctx}: expected a JSON object",
                remedy="fix the golden dataset JSON schema",
            )
        raw_id = entry.get("id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise StandardsError(
                f"Invalid golden dataset {ctx}: 'id' must be a non-empty string",
                remedy="fix the golden dataset JSON schema",
            )
        if raw_id in seen_ids:
            raise StandardsError(
                f"Invalid golden dataset {ctx}: duplicate query id {raw_id!r}",
                remedy="assign unique IDs to every query in the dataset",
            )
        seen_ids.add(raw_id)

        raw_query = entry.get("query")
        if not isinstance(raw_query, str) or not raw_query.strip():
            raise StandardsError(
                f"Invalid golden dataset {ctx}: 'query' must be a non-empty string",
                remedy="fix the golden dataset JSON schema",
            )
        raw_category = entry.get("category")
        if not isinstance(raw_category, str) or not raw_category.strip():
            raise StandardsError(
                f"Invalid golden dataset {ctx}: 'category' must be a non-empty string",
                remedy="fix the golden dataset JSON schema",
            )
        expected = _parse_str_list(
            entry.get("expected_ids"),
            ctx=ctx,
            field="expected_ids",
            required=True,
            non_empty=True,
        )
        assert expected is not None
        forbidden = (
            _parse_str_list(
                entry.get("forbidden_ids"), ctx=ctx, field="forbidden_ids"
            )
            or ()
        )
        overlap = set(expected) & set(forbidden)
        if overlap:
            raise StandardsError(
                f"Invalid golden dataset {ctx}: expected_ids and forbidden_ids overlap: "
                + ", ".join(sorted(overlap)),
                remedy="remove overlapping standard IDs",
            )
        audience = _parse_str_list(entry.get("audience"), ctx=ctx, field="audience")
        languages = _parse_str_list(entry.get("languages"), ctx=ctx, field="languages")
        technologies = _parse_str_list(
            entry.get("technologies"), ctx=ctx, field="technologies"
        )
        scale_profile_raw = entry.get("scale_profile")
        if scale_profile_raw is not None:
            if (
                not isinstance(scale_profile_raw, str)
                or scale_profile_raw not in TIER_ORDER
            ):
                raise StandardsError(
                    f"Invalid golden dataset {ctx}: unknown scale_profile {scale_profile_raw!r}",
                    remedy="use one of: " + ", ".join(TIER_ORDER),
                )
        queries.append(
            GoldenQuery(
                query_id=raw_id,
                query=raw_query,
                category=raw_category,
                expected_ids=expected,
                forbidden_ids=forbidden,
                audience=audience,
                languages=languages,
                technologies=technologies,
                scale_profile=scale_profile_raw,
            )
        )
    return tuple(queries)


def _validate_threshold(name: str, value: float) -> float:
    if not math.isfinite(value) or not (0.0 <= value <= 1.0):
        raise StandardsError(
            f"Invalid threshold {name}={value!r}; expected finite number in [0.0, 1.0]",
            remedy="pass a threshold between 0.0 and 1.0",
        )
    return float(value)


def evaluate_standards_rag(
    repo: Path,
    *,
    dataset_path: Path | None = None,
    min_recall_at_5: float = DEFAULT_MIN_RECALL_AT_5,
    max_noise_ratio: float = DEFAULT_MAX_NOISE_RATIO,
    require_vector: bool = False,
    k_values: Sequence[int] = DEFAULT_EVAL_K_VALUES,
    embedder: StandardsEmbedder | None = None,
    lock_path: Path | None = None,
    config: StandardsConfig | None = None,
) -> EvalReport:
    """Evaluate an existing standards RAG cache against a golden dataset."""
    min_recall = _validate_threshold("min_recall", min_recall_at_5)
    max_noise = _validate_threshold("max_noise", max_noise_ratio)
    ks = tuple(sorted(set(k_values)))
    if not ks or any(k < 1 for k in ks) or 5 not in ks:
        raise StandardsError(
            f"Invalid k_values={list(k_values)!r}; must contain positive ints including 5",
            remedy="use default k_values (1, 3, 5)",
        )

    resolved_dataset = (
        dataset_path.expanduser()
        if dataset_path is not None
        else Path(repo) / DEFAULT_GOLDEN_DATASET_PATH
    )
    queries = load_golden_dataset(resolved_dataset)
    max_k = max(ks)

    results: list[QueryEvalResult] = []
    engines_used: dict[str, int] = {}
    forbidden_violations = 0
    recall_sums: dict[int, float] = {k: 0.0 for k in ks}
    noise_sum = 0.0

    for item in queries:
        search_res = search_standards(
            repo,
            item.query,
            audience=item.audience,
            languages=item.languages,
            technologies=item.technologies,
            scale_profile=item.scale_profile,
            top_k=max_k,
            embedder=embedder,
            lock_path=lock_path,
            config=config,
        )
        if search_res.status != "ok":
            raise StandardsError(
                f"Standards RAG evaluation failed on query {item.query_id!r}: "
                f"{search_res.status} ({search_res.diagnostic or 'no diagnostic'})",
                remedy=(
                    f"rebuild the standards RAG cache with "
                    f"`harness standards index {repo} --rebuild-cache`"
                ),
            )
        returned_ids = tuple(hit.standard_id for hit in search_res.hits)
        expected_set = set(item.expected_ids)
        forbidden_hits = tuple(sorted(set(returned_ids) & set(item.forbidden_ids)))
        forbidden_violations += len(forbidden_hits)

        recall_at_k: dict[int, float] = {}
        for k in ks:
            top_ids = set(returned_ids[:k])
            recall_at_k[k] = len(top_ids & expected_set) / len(expected_set)
            recall_sums[k] += recall_at_k[k]

        top_5 = returned_ids[:5]
        if not top_5:
            noise = 1.0
        else:
            irrelevant = sum(1 for sid in top_5 if sid not in expected_set)
            noise = irrelevant / len(top_5)
        noise_sum += noise

        engines_used[search_res.engine] = engines_used.get(search_res.engine, 0) + 1
        query_passed = not forbidden_hits and (
            not require_vector or search_res.engine == "hybrid"
        )
        results.append(
            QueryEvalResult(
                query_id=item.query_id,
                category=item.category,
                search_status=search_res.status,
                engine=search_res.engine,
                returned_ids=returned_ids,
                expected_ids=item.expected_ids,
                forbidden_hits=forbidden_hits,
                recall_at_k=recall_at_k,
                noise_ratio=noise,
                passed=query_passed,
            )
        )

    total = len(queries)
    mean_recall = {k: recall_sums[k] / total for k in ks}
    mean_noise = noise_sum / total
    vector_ok = not require_vector or (
        engines_used.get("fts5_fallback", 0) == 0
        and engines_used.get("none", 0) == 0
    )
    gate_passed = (
        mean_recall[5] >= min_recall
        and mean_noise <= max_noise
        and forbidden_violations == 0
        and vector_ok
    )
    return EvalReport(
        dataset_path=str(resolved_dataset),
        total_queries=total,
        mean_recall=mean_recall,
        mean_noise_ratio=mean_noise,
        forbidden_violations=forbidden_violations,
        engines_used=engines_used,
        min_recall_at_5=min_recall,
        max_noise_ratio=max_noise,
        require_vector=require_vector,
        gate_passed=gate_passed,
        exit_code=0 if gate_passed else 1,
        query_results=tuple(results),
    )
