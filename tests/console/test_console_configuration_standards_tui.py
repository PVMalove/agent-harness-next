"""Unit tests for pure helpers and gateway methods of the TUI standards configuration screen."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from textual.widgets import Static, TextArea

from harness.configuration_store import StaleConfiguration
from harness.console.tui.configuration_gateway import LocalConfiguration
from harness.console.tui.screens import configuration_standards
from harness.console.tui.screens.configuration_standards import (
    ConfigurationStandardsScreen,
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
        "rag": {
            "enabled": True,
            "vector": False,
            "top_k": 5,
            "min_similarity": 0.2,
            "max_tokens": 4000,
        },
    }
    doc, problems = validate_standards_draft(json.dumps(good))
    assert doc == good and problems == []

    bad_json, problems = validate_standards_draft("{broken")
    assert bad_json is None and problems

    bad_schema, problems = validate_standards_draft(
        json.dumps({**good, "scale_profile": "huge"})
    )
    assert bad_schema is None and any("scale_profile" in p for p in problems)

    rag = good["rag"]
    assert isinstance(rag, dict)
    secret_doc = {
        **good,
        "rag": {**rag, "model": "ghp_123456789012345678901234567890123456"},
    }
    bad_secret, problems = validate_standards_draft(json.dumps(secret_doc))
    assert bad_secret is None and problems


def test_standards_diff_and_rag_summary() -> None:
    before: dict[str, object] = {"scale_profile": "core", "languages": ["any"]}
    after: dict[str, object] = {"scale_profile": "production", "languages": ["python"]}
    assert standards_diff(before, before) == "Изменений нет."
    diff = standards_diff(before, after)
    assert '-  "scale_profile": "core"' in diff
    assert '+  "scale_profile": "production"' in diff

    summary = standards_rag_summary(
        {
            "standards_rag": {
                "enabled": True,
                "top_k": 8,
                "min_recall_at_5": 0.7,
                "max_noise_ratio": 0.3,
            }
        }
    )
    assert "enabled=True" in summary and "top_k=8" in summary
    assert "0.7" in summary and "0.3" in summary

    default_summary = standards_rag_summary({})
    assert default_summary == "используются значения по умолчанию"
    assert not default_summary.startswith("project.json -> standards_rag:")


def test_configuration_standards_load_and_apply_run_io_before_call_from_worker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    class FakeConfigFile:
        document: dict[str, object] = {}

    class FakeSnapshot:
        files = {"project.json": FakeConfigFile()}

    class FakeGateway:
        def standards_snapshot(self, *, force: bool = False) -> dict[str, object]:
            events.append("standards_snapshot")
            return {
                "exists": True,
                "sha256": "abc123def456",
                "document": {"scale_profile": "core"},
                "problems": [],
                "index_exists": False,
            }

        def snapshot(self, *, force: bool = False) -> FakeSnapshot:
            events.append("snapshot")
            return FakeSnapshot()

        def apply_standards(self, document: dict[str, object], expected: str) -> str:
            events.append("apply_standards")
            return ".harness/standards.json записан"

    widgets: dict[str, MagicMock] = {
        "#standards-status": MagicMock(spec=Static),
        "#standards-problems": MagicMock(spec=Static),
        "#standards-rag-summary": MagicMock(spec=Static),
        "#standards-editor": MagicMock(spec=TextArea),
        "#standards-diff": MagicMock(spec=Static),
    }
    captured_callbacks: list[object] = []

    def fake_call_from_worker(_screen: object, callback: object) -> None:
        events.append("call_from_worker")
        captured_callbacks.append(callback)

    monkeypatch.setattr(
        configuration_standards, "call_from_worker", fake_call_from_worker
    )

    screen = ConfigurationStandardsScreen(tmp_path, gateway=FakeGateway())  # type: ignore[arg-type]

    def fake_query_one(selector: str, *_args: object) -> MagicMock:
        return widgets[selector]

    def fake_run_worker(fn: object, **_kwargs: object) -> object:
        assert callable(fn)
        return fn()

    def fake_reload(*, force: bool = False) -> None:
        del force
        events.append("reload")

    screen.query_one = fake_query_one  # type: ignore[method-assign,assignment]
    screen.run_worker = fake_run_worker  # type: ignore[method-assign,assignment]

    screen._load(force=False)
    assert events == ["standards_snapshot", "snapshot", "call_from_worker"]
    apply_cb = captured_callbacks.pop()
    assert callable(apply_cb)
    apply_cb()
    assert widgets["#standards-rag-summary"].update.call_args[0][0] == (
        "project.json -> standards_rag: используются значения по умолчанию"
    )

    events.clear()
    screen._apply({"scale_profile": "core"}, "abc123def456")
    assert events == ["apply_standards", "call_from_worker"]
    done_cb = captured_callbacks.pop()
    assert callable(done_cb)
    # Prevent recursive reload from mutating expectations while verifying done().
    screen._load = fake_reload  # type: ignore[method-assign]
    done_cb()
    assert events == ["apply_standards", "call_from_worker", "reload"]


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
