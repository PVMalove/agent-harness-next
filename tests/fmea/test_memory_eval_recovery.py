"""FMEA memory-eval-*: detection of a bad dataset or threshold and recovery after the fix (ADR 0041)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId
from harness.memory.eval import MemoryEvalError, evaluate_memory, load_golden_dataset

VALID_ROW = {"id": 1, "title": "Title", "query": "query", "expected_sources": ["pkg/a.py"]}
INVALID_DATASETS = {
    "not_json": "{not json",
    "empty_list": "[]",
    "row_not_object": "[1]",
    "duplicate_id": json.dumps([VALID_ROW, VALID_ROW]),
    "empty_query": json.dumps([{**VALID_ROW, "query": " "}]),
    "no_sources": json.dumps([{**VALID_ROW, "expected_sources": []}]),
    "absolute_source": json.dumps([{**VALID_ROW, "expected_sources": ["/etc/passwd"]}]),
    "duplicate_source": json.dumps([{**VALID_ROW, "expected_sources": ["a.py", "a.py"]}]),
}


def _assert_fmea(error: MemoryEvalError, fmea: FmeaId) -> None:
    entry = find_entry(fmea)
    assert entry is not None
    assert error.fmea is fmea
    assert error.remedy == entry.recovery


@pytest.mark.fmea
@pytest.mark.parametrize("text", INVALID_DATASETS.values(), ids=INVALID_DATASETS.keys())
def test_memory_eval_dataset_invalid_recovers_after_the_dataset_is_fixed(
    tmp_path: Path, text: str
) -> None:
    dataset = tmp_path / "dataset.json"
    dataset.write_text(text, encoding="utf-8")

    with pytest.raises(MemoryEvalError) as caught:
        load_golden_dataset(dataset)
    _assert_fmea(caught.value, FmeaId.MEMORY_EVAL_DATASET_INVALID)

    dataset.write_text(json.dumps([VALID_ROW]), encoding="utf-8")
    assert load_golden_dataset(dataset) == [VALID_ROW]


@pytest.mark.fmea
def test_memory_eval_dataset_missing_recovers_after_the_path_exists(tmp_path: Path) -> None:
    dataset = tmp_path / "missing.json"

    with pytest.raises(MemoryEvalError) as caught:
        load_golden_dataset(dataset)
    _assert_fmea(caught.value, FmeaId.MEMORY_EVAL_DATASET_MISSING)
    assert str(dataset) in caught.value.message

    dataset.write_text(json.dumps([VALID_ROW]), encoding="utf-8")
    assert load_golden_dataset(dataset) == [VALID_ROW]


@pytest.mark.fmea
@pytest.mark.parametrize(
    ("min_recall", "max_noise"), [(1.5, 0.7), (0.6, -0.1), (float("nan"), 0.7)]
)
def test_memory_eval_threshold_invalid_recovers_with_thresholds_in_range(
    tmp_path: Path, min_recall: float, max_noise: float
) -> None:
    with pytest.raises(MemoryEvalError) as caught:
        evaluate_memory(
            tmp_path, dataset=[VALID_ROW], min_recall_at_5=min_recall, max_noise_ratio=max_noise
        )
    _assert_fmea(caught.value, FmeaId.MEMORY_EVAL_THRESHOLD_INVALID)

    report = evaluate_memory(tmp_path, dataset=[VALID_ROW], min_recall_at_5=0.6, max_noise_ratio=0.7)
    assert report.total_queries == 1
