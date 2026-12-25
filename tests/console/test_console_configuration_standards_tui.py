"""Unit tests for pure helpers and gateway methods of the TUI standards configuration screen."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.configuration_store import StaleConfiguration
from harness.console.tui.configuration_gateway import LocalConfiguration
from harness.console.tui.screens.configuration_standards import (
    standards_diff,
    standards_rag_summary,
    validate_standards_draft,
)


def test_validate_standards_draft_accepts_valid_and_rejects_bad_input() -> None:
    good: dict[str, object] = {
        "scale_profile": "production",
        "languages": ["python"],
        "technologies": ["postgresql"],
        "context_package": {"max_tokens": 4000},
        "rag": {"enabled": True, "vector": False, "top_k": 5, "min_similarity": 0.2, "max_tokens": 4000},
    }
    doc, problems = validate_standards_draft(json.dumps(good))
    assert doc == good and problems == []

    bad_json, problems = validate_standards_draft("{broken")
    assert bad_json is None and problems

    bad_schema, problems = validate_standards_draft(json.dumps({**good, "scale_profile": "huge"}))
    assert bad_schema is None and any("scale_profile" in p for p in problems)

    rag = good["rag"]
    assert isinstance(rag, dict)
    secret_doc = {**good, "rag": {**rag, "model": "ghp_123456789012345678901234567890123456"}}
    bad_secret, problems = validate_standards_draft(json.dumps(secret_doc))
    assert bad_secret is None and problems


def test_standards_diff_and_rag_summary() -> None:
    before: dict[str, object] = {"scale_profile": "core", "languages": ["any"]}
    after: dict[str, object] = {"scale_profile": "production", "languages": ["python"]}
    assert standards_diff(before, before) == "Изменений нет."
    diff = standards_diff(before, after)
    assert "-  \"scale_profile\": \"core\"" in diff
    assert "+  \"scale_profile\": \"production\"" in diff

    summary = standards_rag_summary(
        {"standards_rag": {"enabled": True, "top_k": 8, "min_recall_at_5": 0.7, "max_noise_ratio": 0.3}}
    )
    assert "enabled=True" in summary and "top_k=8" in summary
    assert "0.7" in summary and "0.3" in summary


def test_local_configuration_standards_round_trip(tmp_path: Path) -> None:
    gateway = LocalConfiguration(tmp_path)
    initial = gateway.standards_snapshot()
    assert initial["exists"] is False and initial["sha256"] == ""
    doc: dict[str, object] = {
        "scale_profile": "highload",
        "languages": ["python"],
        "technologies": ["redis"],
    }
    message = gateway.apply_standards(doc, "")
    assert ".harness/standards.json" in message
    saved = gateway.standards_snapshot()
    assert saved["exists"] is True and saved["document"] == doc
    with pytest.raises(StaleConfiguration):
        gateway.apply_standards(doc, "")
