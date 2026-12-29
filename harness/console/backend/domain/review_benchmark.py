"""The comparison of two `review-benchmark-report.v1` documents (ADR 0055).

Two runs are comparable only when they measured the same cases of the same corpus with the same
number of repeats and the same budget. A refused comparison carries its reasons and no number, so
no reader can take the difference for an improvement or a regression."""

from __future__ import annotations

from ....json_types import JsonObject

METRICS = ("recall", "precision", "fp_rate")
USAGE = ("duration_ms", "tokens", "cost_usd")
# The run state in which the report is exactly what its raw facts and decisions give.
OK = "ok"


def _reason(field: str, baseline: object, variant: object) -> JsonObject:
    return {"field": field, "baseline": _text(baseline), "variant": _text(variant)}


def _text(value: object) -> str:
    """One value of a reason: a list or an object in a stable order."""
    if isinstance(value, list):
        return ", ".join(sorted(str(item) for item in value))
    if isinstance(value, dict):
        return ", ".join(f"{key}={value[key]}" for key in sorted(value))
    return str(value)


def _difference(baseline: JsonObject, variant: JsonObject) -> list[JsonObject]:
    """Why the two reports measured different things; empty for one fingerprint."""
    if baseline["comparison_fingerprint"] == variant["comparison_fingerprint"]:
        return []
    corpus = "corpus_version", "split", "manifest_sha256", "case_ids"
    pairs = [
        *((name, baseline["corpus"][name], variant["corpus"][name]) for name in corpus),
        *((name, baseline[name], variant[name]) for name in ("repeats", "budget")),
    ]
    reasons = [_reason(*pair) for pair in pairs if pair[1] != pair[2]]
    return reasons or [
        _reason(
            "comparison_fingerprint",
            baseline["comparison_fingerprint"],
            variant["comparison_fingerprint"],
        )
    ]


def _delta(baseline: float | None, variant: float | None) -> float | None:
    """The variant minus the baseline; no number without both of them."""
    return None if baseline is None or variant is None else variant - baseline


def _metrics(baseline: JsonObject, variant: JsonObject) -> JsonObject:
    def side(metric: JsonObject) -> JsonObject:
        return {key: metric[key] for key in ("median", "min", "max")}

    return {
        name: {
            "baseline": side(baseline[name]),
            "variant": side(variant[name]),
            "delta": _delta(baseline[name]["median"], variant[name]["median"]),
        }
        for name in METRICS
    }


def _provisional(report: JsonObject) -> bool:
    """True while a human decision or a missing session can still change the metrics."""
    return bool(report["adjudication"]["status"] == "pending" or report["incomplete_runs"] > 0)


def _refused(reasons: list[JsonObject]) -> JsonObject:
    return {
        "state": "refused",
        "reasons": reasons,
        "provisional": False,
        "metrics": None,
        "categories": None,
        "macro_average": None,
        "usage": None,
    }


def compare_reports(baseline: JsonObject, variant: JsonObject) -> JsonObject:
    """The variant against the baseline, or the refusal when their fingerprints differ."""
    reasons = _difference(baseline, variant)
    if reasons:
        return _refused(reasons)
    return {
        "state": "comparable",
        "reasons": [],
        "provisional": _provisional(baseline) or _provisional(variant),
        "metrics": _metrics(baseline["metrics"], variant["metrics"]),
        # One fingerprint means the same cases, so both reports have the same categories.
        "categories": {
            name: _metrics(metrics, variant["categories"][name])
            for name, metrics in baseline["categories"].items()
        },
        "macro_average": {
            name: {
                "baseline": baseline["macro_average"][name],
                "variant": variant["macro_average"][name],
                "delta": _delta(
                    baseline["macro_average"][name]["value"],
                    variant["macro_average"][name]["value"],
                ),
            }
            for name in METRICS
        },
        "usage": {
            name: {
                "baseline": baseline["usage"][name],
                "variant": variant["usage"][name],
                "delta": _delta(baseline["usage"][name], variant["usage"][name]),
            }
            for name in USAGE
        },
    }


def compare_runs(baseline: JsonObject, variant: JsonObject) -> JsonObject:
    """`compare_reports` for two entries of the run list: a run is never compared with itself,
    and only a report that follows from its raw facts and decisions is compared at all."""
    reasons = []
    if baseline["run_id"] == variant["run_id"]:
        reasons.append(_reason("run_id", baseline["run_id"], variant["run_id"]))
    if (baseline["state"], variant["state"]) != (OK, OK):
        reasons.append(_reason("run_state", baseline["state"], variant["state"]))
    if baseline["report"] is not None and variant["report"] is not None:
        reasons.extend(_difference(baseline["report"], variant["report"]))
    if reasons:
        return _refused(reasons)
    return compare_reports(baseline["report"], variant["report"])
