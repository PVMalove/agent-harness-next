"""Tests for Gemini delivery_stats, cost estimation, rates.example.json and renderers (#1449)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from harness.reporting.common import MISSING
from harness.reporting.cost import estimate_cost, load_rates
from harness.reporting.delivery_stats import gemini_usage
from harness.reporting.render_html import build_html
from harness.reporting.terminal import render_terminal

ROOT = Path(__file__).resolve().parents[2]


def _write_jsonl(path: Path, records: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(item) for item in records) + "\n", encoding="utf-8"
    )


def test_gemini_usage_aggregates_deduplicated_turns_and_filters_repo_and_window(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "my-repo"
    other_repo = tmp_path / "other-repo"
    repo.mkdir()
    other_repo.mkdir()

    gemini_root = tmp_path / ".gemini"
    proj_dir = gemini_root / "tmp" / "proj-a"
    other_dir = gemini_root / "tmp" / "proj-b"
    proj_dir.mkdir(parents=True)
    other_dir.mkdir(parents=True)
    (proj_dir / ".project_root").write_text(str(repo), encoding="utf-8")
    (other_dir / ".project_root").write_text(str(other_repo), encoding="utf-8")

    # Duplicate id 'm1' simulates append-only toolCalls update; must count only last record.
    _write_jsonl(
        proj_dir / "chats" / "session-2026-12-13T10-00-abc.jsonl",
        [
            {"$set": {"status": "running"}},
            {
                "id": "m1",
                "type": "gemini",
                "timestamp": "2026-12-13T10:05:00Z",
                "model": "gemini-3-pro-preview",
                "tokens": {"input": 400, "cached": 100, "output": 50, "thoughts": 20, "tool": 10},
            },
            {
                "id": "m1",
                "type": "gemini",
                "timestamp": "2026-12-13T10:05:02Z",
                "model": "gemini-3-pro-preview",
                "tokens": {"input": 550, "cached": 200, "output": 80, "thoughts": 30, "tool": 15},
            },
            {
                "id": "m2",
                "type": "gemini",
                "timestamp": "2026-12-13T10:10:00Z",
                "model": "gemini-3-flash-preview",
                "tokens": {"input": 300, "cached": 50, "output": 40, "thoughts": 5, "tool": 0},
            },
            # Outside time window -> excluded.
            {
                "id": "m3",
                "type": "gemini",
                "timestamp": "2026-12-13T14:00:00Z",
                "model": "gemini-3-pro-preview",
                "tokens": {"input": 9999, "cached": 0, "output": 9999},
            },
        ],
    )
    # Different repo -> excluded.
    _write_jsonl(
        other_dir / "chats" / "session-2026-12-13T10-00-xyz.jsonl",
        [
            {
                "id": "o1",
                "type": "gemini",
                "timestamp": "2026-12-13T10:06:00Z",
                "model": "gemini-3-pro-preview",
                "tokens": {"input": 7777, "cached": 0, "output": 7777},
            }
        ],
    )

    window = (
        datetime(2026, 12, 13, 10, 0, tzinfo=UTC),
        datetime(2026, 12, 13, 11, 0, tzinfo=UTC),
    )
    usage = gemini_usage(gemini_root, repo, window)
    assert usage["status"] == "ok"
    assert usage["attribution"] == "estimated"
    assert usage["turns"] == 2
    assert usage["sessions"] == 1
    assert usage["models"]["gemini-3-pro-preview"]["input_tokens"] == 550
    assert usage["models"]["gemini-3-pro-preview"]["cached_input_tokens"] == 200
    assert usage["models"]["gemini-3-pro-preview"]["output_tokens"] == 80
    assert usage["models"]["gemini-3-pro-preview"]["turns"] == 1
    assert usage["models"]["gemini-3-flash-preview"]["input_tokens"] == 300

    missing = gemini_usage(tmp_path / "does-not-exist", repo, window)
    assert missing["status"] == MISSING


def test_estimate_cost_supports_gemini_zero_rates_and_legacy_signature() -> None:
    rates_example = ROOT / "harness/reporting/rates.example.json"
    raw_example = json.loads(rates_example.read_text(encoding="utf-8"))
    assert "gemini-3-pro-preview" in raw_example["models"]
    assert raw_example["models"]["gemini-3-pro-preview"]["input"] == 0.0
    assert load_rates(rates_example)["status"] == MISSING

    claude = {"status": MISSING, "reason": "none"}
    codex = {
        "status": "ok",
        "models": {
            "gpt-6.1-sol": {
                "input_tokens": 1_000_000,
                "cached_input_tokens": 500_000,
                "cache_write_input_tokens": 0,
                "output_tokens": 100_000,
                "turns": 2,
            }
        },
    }
    gemini = {
        "status": "ok",
        "models": {
            "gemini-3-pro-preview": {
                "input_tokens": 1_000_000,
                "cached_input_tokens": 400_000,
                "output_tokens": 200_000,
                "turns": 3,
            },
            "gemini-3-flash-preview": {
                "input_tokens": 500_000,
                "cached_input_tokens": 0,
                "output_tokens": 50_000,
                "turns": 1,
            },
        },
    }
    rates = {
        "status": "ok",
        "currency": "USD",
        "effective_date": "2026-12-13",
        "source": "test",
        "models": {
            "gpt-6.1-sol": {
                "input": 2.0,
                "output": 8.0,
                "cache_write_multiplier": 1.0,
                "cache_read_multiplier": 0.1,
            },
            "gemini-3-pro-preview": {
                "input": 2.0,
                "output": 10.0,
                "cache_write_multiplier": 1.0,
                "cache_read_multiplier": 0.25,
            },
            "gemini-3-flash-preview": {
                "input": 0.0,
                "output": 0.0,
                "cache_write_multiplier": 1.0,
                "cache_read_multiplier": 0.1,
            },
        },
    }

    # Legacy 3-argument call still works identically.
    legacy = estimate_cost(claude, codex, rates)
    assert legacy["status"] == "ok"
    assert [m["model"] for m in legacy["per_model"]] == ["gpt-6.1-sol"]

    # Generalized call with Gemini prices pro-preview and marks flash-preview (0.0) unpriced.
    combined = estimate_cost(claude, codex, rates, gemini)
    assert combined["status"] == "ok"
    assert combined["unpriced_models"] == ["gemini-3-flash-preview"]
    by_model = {m["model"]: m for m in combined["per_model"]}
    # fresh=600k * 2/1M = 1.2; cached=400k * 2/1M * 0.25 = 0.2; out=200k * 10/1M = 2.0 -> 3.4
    assert by_model["gemini-3-pro-preview"]["cost"] == 3.4
    assert combined["total"] > legacy["total"]


def test_terminal_and_html_render_gemini_present_and_missing() -> None:
    base_report = {
        "generated_at": "2026-12-13T12:00:00+00:00",
        "repository": "demo",
        "epic": {"number": 1444, "title": "Gemini"},
        "tickets": [],
        "tickets_closed": 1,
        "tickets_total": 2,
        "claude": {"status": MISSING, "reason": "нет сессий Claude"},
        "codex": {"status": MISSING, "reason": "нет сессий Codex"},
        "gemini": {
            "status": "ok",
            "attribution": "estimated",
            "attribution_note": "оценка по репозиторию",
            "sessions": 1,
            "turns": 2,
            "models": {
                "gemini-3-pro-preview": {
                    "input_tokens": 5000,
                    "cached_input_tokens": 1000,
                    "output_tokens": 800,
                    "turns": 2,
                }
            },
        },
        "cache": MISSING,
        "cost": {"status": MISSING, "reason": "тариф не настроен"},
        "volume": {
            "totals": {"insertions": 10, "deletions": 2, "files": 1, "commits": 1},
            "entries": [],
            "adr_added": [],
        },
        "adr_added": 0,
        "orchestration": {"status": MISSING, "reason": "нет данных"},
    }

    term_ok = render_terminal(base_report)
    assert "Gemini gemini-3-pro-preview" in term_ok
    html_ok = build_html(base_report)
    assert "Gemini · по моделям" in html_ok
    assert "gemini-3-pro-preview" in html_ok

    missing_report = {
        **base_report,
        "gemini": {"status": MISSING, "reason": "нет сессий Gemini"},
    }
    term_missing = render_terminal(missing_report)
    assert "Gemini: нет сессий Gemini" in term_missing
    html_missing = build_html(missing_report)
    assert "Gemini · по моделям" in html_missing
    assert "нет сессий Gemini" in html_missing
