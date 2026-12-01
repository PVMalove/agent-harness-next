"""Repo Map budget accounting agrees with the shared token estimator on ASCII and non-ASCII bytes."""

from __future__ import annotations

import json

import pytest

from harness.repo_map import budget
from harness.repo_map.graph import Diagnostic, EdgeRecord
from harness.token_estimator import estimate_tokens, utf8_byte_counts


def _skewed(ascii_bytes: int, non_ascii_bytes: int) -> int:
    """An estimator that prices non-ASCII bytes far above ASCII ones."""
    return -(-(ascii_bytes + 9 * non_ascii_bytes) // 4)


def _skewed_text(text: str) -> int:
    return _skewed(*utf8_byte_counts(text.encode("utf-8")))


def _files() -> dict[str, dict[str, object]]:
    return {
        "a.py": {"path": "a.py", "signatures": ["def run(x: int) -> str"]},
        "docs/описание.md": {"path": "docs/описание.md", "summary": "Русский текст " * 6},
        "b.py": {"path": "b.py", "signatures": ["def helper() -> None"]},
        "c.py/модуль": {"path": "c.py/модуль", "signatures": ["def ещё() -> None"]},
    }


def _edges() -> list[EdgeRecord]:
    return [
        {"source": "a.py", "target": "b.py", "kind": "import", "confidence": "high"},
        {
            "source": "c.py/модуль",
            "target": "docs/описание.md",
            "kind": "reference",
            "confidence": "низкая",
        },
    ]


def _diagnostics() -> list[Diagnostic]:
    return [{"path": "c.py/модуль", "code": "syntax_error"}]


def _payload() -> dict[str, object]:
    return {"version": 1, "commit": "0" * 40, "parser": "test"}


def test_sized_estimate_matches_estimator_of_the_serialized_map() -> None:
    payload = {**_payload(), "files": list(_files().values())}
    text, size = budget.sized(payload)
    assert json.loads(text)["estimated_tokens"] == size
    assert size == estimate_tokens(text)


def test_sized_uses_ascii_and_non_ascii_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(budget, "estimate_tokens_for_counts", _skewed)
    payload = {**_payload(), "files": list(_files().values())}
    text, size = budget.sized(payload)
    assert size == _skewed_text(text)


@pytest.mark.parametrize("max_tokens", [120, 160, 200, 260, 400])
def test_selection_counts_non_ascii_bytes_exactly(
    monkeypatch: pytest.MonkeyPatch, max_tokens: int
) -> None:
    monkeypatch.setattr(budget, "estimate_tokens_for_counts", _skewed)
    files = _files()
    ordered = list(files)
    text = budget.select_within_budget(
        _payload(), ordered, files, _edges(), _diagnostics(), max_tokens
    )
    result = json.loads(text)
    assert result["estimated_tokens"] == _skewed_text(text)
    assert result["estimated_tokens"] <= max_tokens
    chosen = [item["path"] for item in result["files"]]
    # Each skipped file is skipped because the map with it would exceed the budget.
    for path in ordered:
        if path in chosen:
            continue
        keep = {*chosen, path}
        trial = {
            **_payload(),
            "files": [files[name] for name in ordered if name in keep],
            "edges": [
                edge
                for edge in _edges()
                if edge["source"] in keep and edge["target"] in keep
            ],
            "diagnostics": [d for d in _diagnostics() if d["path"] in keep],
        }
        assert budget.sized(trial)[1] > max_tokens


def test_byte_only_estimate_keeps_its_signature() -> None:
    assert budget.converged_estimate(10) == budget.converged_estimate_for_counts(0, 10)
