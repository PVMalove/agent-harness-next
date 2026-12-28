"""The strict parser of `review-benchmark-report.v1` (ADR 0055).

The document belongs to the research track only: Release Gate and Publisher never read it.
"""

from __future__ import annotations

from collections.abc import Mapping

from . import fields
from .corpus import CATEGORIES, SPLITS, VERSIONS
from .record import MINIMUM_REPEATS, VERDICTS, Agent, parse_budget
from .scorer import DISPUTE_REASONS, METRICS, REPORT_SCHEMA, REPRO_STATES, spread

DOCUMENT_KEYS = frozenset(
    {
        "schema", "run_id", "run_sha256", "generated_at", "corpus", "reviewer", "budget",
        "adjudicator", "repeats", "sessions", "incomplete_runs", "incomplete_details", "metrics",
        "categories", "macro_average", "detected", "findings", "layers", "usage", "adjudication",
        "comparison_fingerprint",
    }
)
_METRIC_KEYS = frozenset({"per_repeat", "median", "min", "max"})
_FINDING_KEYS = ("duplicates", "confirmed_tp", "confirmed_fp", "other_valid", "disputed")

render_report = fields.render


def _counts(value: object, where: str, keys: tuple[str, ...]) -> dict[str, int]:
    data = fields.obj(value, where, frozenset(keys))
    return {key: fields.integer(data[key], f"{where}.{key}") for key in keys}


def _metric_set(value: object, where: str, repeats: int) -> None:
    """Every metric must be exactly what its numerators and denominators give."""
    data = fields.obj(value, where, frozenset(METRICS))
    for name in METRICS:
        place = f"{where}.{name}"
        metric = fields.obj(data[name], place, _METRIC_KEYS)
        points = []
        for item in fields.items(metric["per_repeat"], f"{place}.per_repeat"):
            point = fields.obj(item, place, frozenset({"numerator", "denominator", "value"}))
            points.append(
                (
                    fields.integer(point["numerator"], f"{place}.numerator"),
                    fields.integer(point["denominator"], f"{place}.denominator"),
                )
            )
        if len(points) != repeats or any(top > bottom for top, bottom in points):
            raise fields.refuse(place, "must hold one share from 0 to 1 per repeat")
        if dict(metric) != spread(points):
            raise fields.refuse(place, "does not follow from its numerators and denominators")


def _incomplete(data: Mapping[str, object]) -> None:
    sessions = _counts(data["sessions"], "report.sessions", ("total", "completed"))
    details = fields.items(data["incomplete_details"], "report.incomplete_details")
    for item in details:
        entry = fields.obj(
            item, "report.incomplete_details[]", frozenset({"case_id", "version", "repeat", "reason"})
        )
        fields.text(entry["case_id"], "report.incomplete_details[].case_id")
        fields.member(entry["version"], "report.incomplete_details[].version", VERSIONS)
        fields.integer(entry["repeat"], "report.incomplete_details[].repeat", 1)
        fields.text(entry["reason"], "report.incomplete_details[].reason")
    count = fields.integer(data["incomplete_runs"], "report.incomplete_runs")
    if not count == len(details) == sessions["total"] - sessions["completed"]:
        raise fields.refuse("report.incomplete_runs", "must equal total - completed sessions")


def _findings(data: Mapping[str, object]) -> None:
    findings = _counts(data["findings"], "report.findings", ("reported", *_FINDING_KEYS))
    if findings["reported"] != sum(findings[key] for key in _FINDING_KEYS):
        raise fields.refuse("report.findings", "the parts must add up to reported")
    layers = fields.obj(
        data["layers"], "report.layers", frozenset({"structural", "repro", "advisory"})
    )
    _counts(
        layers["structural"],
        "report.layers.structural",
        ("matched", "mismatched", "correct_version"),
    )
    _counts(layers["repro"], "report.layers.repro", REPRO_STATES)
    _counts(layers["advisory"], "report.layers.advisory", (*VERDICTS, "missing"))
    adjudication = fields.obj(
        data["adjudication"], "report.adjudication", frozenset({"status", "sha256", "open"})
    )
    fields.digest(adjudication["sha256"], "report.adjudication.sha256")
    waiting = fields.items(adjudication["open"], "report.adjudication.open")
    for item in waiting:
        entry = fields.obj(
            item,
            "report.adjudication.open[]",
            frozenset({"finding_id", "case_id", "version", "reason"}),
        )
        fields.text(entry["finding_id"], "report.adjudication.open[].finding_id")
        fields.text(entry["case_id"], "report.adjudication.open[].case_id")
        fields.member(entry["version"], "report.adjudication.open[].version", VERSIONS)
        fields.member(entry["reason"], "report.adjudication.open[].reason", DISPUTE_REASONS)
    if (
        len(waiting) != findings["disputed"]
        or adjudication["status"] != ("pending" if waiting else "complete")
    ):
        raise fields.refuse("report.adjudication", "must be pending exactly while findings are open")


def _optional_number(value: object, where: str) -> None:
    if value is not None:
        fields.number(value, where)


def parse_report(content: str) -> Mapping[str, object]:
    """Validate a report text: exact keys, closed vocabularies, and sums that add up."""
    data = fields.obj(fields.parse_json(content, "report"), "report", DOCUMENT_KEYS)
    fields.member(data["schema"], "report.schema", (REPORT_SCHEMA,))
    for key in ("run_id", "generated_at"):
        fields.text(data[key], f"report.{key}")
    for key in ("run_sha256", "comparison_fingerprint"):
        fields.digest(data[key], f"report.{key}")
    corpus = fields.obj(
        data["corpus"],
        "report.corpus",
        frozenset({"corpus_version", "split", "manifest_sha256", "case_ids"}),
    )
    fields.text(corpus["corpus_version"], "report.corpus.corpus_version")
    fields.member(corpus["split"], "report.corpus.split", SPLITS)
    fields.digest(corpus["manifest_sha256"], "report.corpus.manifest_sha256")
    fields.texts(corpus["case_ids"], "report.corpus.case_ids")
    parse_budget(data["budget"], "report.budget")
    if not isinstance(data["reviewer"], dict) or "budget" in data["reviewer"]:
        raise fields.refuse("report.reviewer", "must be an object; the budget is report.budget")
    Agent.from_json({**data["reviewer"], "budget": data["budget"]}, "report.reviewer")
    if data["adjudicator"] is not None:
        Agent.from_json(data["adjudicator"], "report.adjudicator")
    repeats = fields.integer(data["repeats"], "report.repeats", MINIMUM_REPEATS)
    _incomplete(data)
    _metric_set(data["metrics"], "report.metrics", repeats)
    if not isinstance(data["categories"], dict) or not data["categories"]:
        raise fields.refuse("report.categories", "must be a non-empty object")
    for name, value in data["categories"].items():
        fields.member(name, "report.categories", CATEGORIES)
        _metric_set(value, f"report.categories.{name}", repeats)
    macro = fields.obj(data["macro_average"], "report.macro_average", frozenset(METRICS))
    for name in METRICS:
        place = f"report.macro_average.{name}"
        average = fields.obj(macro[name], place, frozenset({"value", "categories"}))
        _optional_number(average["value"], f"{place}.value")
        fields.integer(average["categories"], f"{place}.categories")
    detected = fields.obj(
        data["detected"], "report.detected", frozenset({"cases", "categories"})
    )
    fields.texts(detected["cases"], "report.detected.cases")
    fields.texts(detected["categories"], "report.detected.categories")
    _findings(data)
    usage = fields.obj(
        data["usage"], "report.usage", frozenset({"duration_ms", "tokens", "cost_usd"})
    )
    fields.integer(usage["duration_ms"], "report.usage.duration_ms")
    _optional_number(usage["tokens"], "report.usage.tokens")
    _optional_number(usage["cost_usd"], "report.usage.cost_usd")
    return data
