"""FMEA stats-baseline-outdated: detection in load_baseline and recovery after regeneration (ADR 0041)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.reporting.baseline import baseline_snapshot, load_baseline, save_baseline
from harness.reporting.common import BASELINE_SCHEMA_VERSION, StatsError

TELEMETRY = {"status": "ok", "input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
OUTDATED = {
    "schema_version": {"schema_version": BASELINE_SCHEMA_VERSION - 1},
    "providers_and_epic": {"schema_version": BASELINE_SCHEMA_VERSION},
    "provider_telemetry": {
        "schema_version": BASELINE_SCHEMA_VERSION,
        "providers": {"claude": TELEMETRY},
        "epic": {},
    },
    "token_fields": {
        "schema_version": BASELINE_SCHEMA_VERSION,
        "providers": {"claude": {"status": "ok"}, "codex": TELEMETRY},
        "epic": {},
    },
}
REPORT = {
    "generated_at": "2026-11-30T00:00:00+00:00",
    "repository": "example/repository",
    "epic": {"number": 1, "title": "Epic"},
    "claude": {
        "status": "ok",
        "models": {
            "model": {
                "input_tokens": 3,
                "cache_creation_input_tokens": 1,
                "cache_read_input_tokens": 2,
                "output_tokens": 4,
            }
        },
    },
    "codex": {"status": "missing", "reason": "no telemetry"},
}


BROKEN = {name: json.dumps(document) for name, document in OUTDATED.items()}
BROKEN["not_json"] = '{"schema_version": '


@pytest.mark.fmea
@pytest.mark.parametrize("text", BROKEN.values(), ids=BROKEN.keys())
def test_stats_baseline_recovers_after_regeneration(tmp_path: Path, text: str) -> None:
    path = tmp_path / "baseline.json"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(StatsError) as caught:
        load_baseline(path)

    entry = find_entry(FmeaId.STATS_BASELINE_OUTDATED)
    assert entry is not None
    assert caught.value.fmea is FmeaId.STATS_BASELINE_OUTDATED
    assert caught.value.remedy == entry.recovery
    assert str(path) in caught.value.message

    snapshot = baseline_snapshot(REPORT)
    save_baseline(snapshot, path)

    assert load_baseline(path) == snapshot
