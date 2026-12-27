"""Repo Map budget accounting agrees with the shared token estimator on ASCII and non-ASCII bytes."""

from __future__ import annotations

import json

import pytest

from harness.repo_map import budget, contract
from harness.repo_map.graph import Diagnostic, EdgeRecord, rank_paths
from harness.token_estimator import estimate_tokens, utf8_byte_counts


def _skewed(ascii_bytes: int, non_ascii_bytes: int) -> int:
    """An estimator that prices non-ASCII bytes far above ASCII ones."""
    return -(-(ascii_bytes + 9 * non_ascii_bytes) // 4)


def _skewed_text(text: str) -> int:
    return _skewed(*utf8_byte_counts(text.encode("utf-8")))


def _files() -> dict[str, dict[str, object]]:
    return {
        "a.py": {"path": "a.py", "signatures": ["def run(x: int) -> str"]},
        "docs/описание.md": {
            "path": "docs/описание.md",
            "summary": "Русский текст " * 6,
        },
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
    assert result["estimated_tokens"] == _skewed_text(_without_omitted(text))
    assert result["estimated_tokens"] <= max_tokens
    chosen = [item["path"] for item in result["files"]]
    assert result["omitted"] == {
        "budget": sorted(set(ordered) - set(chosen)),
        "unreachable": [],
    }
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


def _without_omitted(text: str) -> str:
    """The serialized map without its `omitted` diagnostics, which `estimated_tokens` leaves out."""
    result = json.loads(text)
    result.pop("omitted", None)
    return budget.encode(result)


def _big(path: str) -> dict[str, object]:
    return {
        "path": path,
        "signatures": [f"def {path[0]}{index}() -> None" for index in range(40)],
    }


def _task_map(
    max_tokens: int, seeds: list[str]
) -> tuple[list[str], dict[str, list[str]]]:
    """The kept paths and `omitted` of a map where a seed `a.py` imports the large `b.py` and the
    large `c.py` has no edge to any seed."""
    files: dict[str, dict[str, object]] = {
        "a.py": {"path": "a.py"},
        "b.py": _big("b.py"),
        "c.py": _big("c.py"),
    }
    edges: list[EdgeRecord] = [
        {"source": "a.py", "target": "b.py", "kind": "import", "confidence": "high"}
    ]
    ranking = rank_paths(list(files), edges, seeds)
    text = budget.select_within_budget(
        _payload(),
        ranking.ordered,
        files,
        edges,
        [],
        max_tokens,
        unreachable=ranking.unreachable,
    )
    result = json.loads(text)
    assert result["estimated_tokens"] == estimate_tokens(_without_omitted(text))
    assert result["estimated_tokens"] <= max_tokens
    kept: list[str] = [item["path"] for item in result["files"]]
    omitted: dict[str, list[str]] = result["omitted"]
    return kept, omitted


def test_task_map_names_budget_and_unreachable_reasons() -> None:
    kept, omitted = _task_map(60, ["a.py"])
    assert kept == ["a.py"]
    assert omitted == {"budget": ["b.py"], "unreachable": ["c.py"]}


def test_general_map_without_seeds_omits_only_for_budget() -> None:
    kept, omitted = _task_map(60, [])
    assert omitted == {
        "budget": sorted({"a.py", "b.py", "c.py"} - set(kept)),
        "unreachable": [],
    }
    assert omitted["budget"]


def test_ranking_marks_unreachable_paths_ignoring_low_confidence_edges() -> None:
    edges: list[EdgeRecord] = [
        {
            "source": "a.py",
            "target": "b.py",
            "kind": "ambiguous-name-ref",
            "confidence": "low",
        },
        {"source": "a.py", "target": "c.py", "kind": "import", "confidence": "high"},
    ]
    ranking = rank_paths(["a.py", "b.py", "c.py"], edges, ["a.py"])
    assert ranking.ordered == ["a.py", "c.py", "b.py"]
    assert ranking.unreachable == {"b.py"}
    assert rank_paths(["a.py", "b.py"], edges, []).unreachable == frozenset()


def _valid_map(**extra: object) -> dict[str, object]:
    return {
        "schema_version": 1,
        "commit": "0" * 40,
        "tier": "minimal",
        "parser": "path-only",
        "degradation_reason": "policy",
        "token_estimator_version": "1",
        "parser_provenance": {
            "policy_mode": "portable",
            "policy_sha256": None,
            "max_file_bytes": 1,
            "max_files": 1,
            "timeout_seconds": 1,
            "max_tokens": 1,
        },
        "files": [],
        "edges": [],
        "diagnostics": [],
        "estimated_tokens": 0,
        **extra,
    }


def test_contract_accepts_a_map_with_or_without_omitted() -> None:
    assert contract.validation_error(_valid_map()) is None
    omitted = {"budget": ["b.py"], "unreachable": []}
    assert contract.validation_error(_valid_map(omitted=omitted)) is None


@pytest.mark.parametrize(
    "omitted",
    [
        {"budget": []},
        {"budget": [], "unreachable": [], "no-path": []},
        {"budget": [1], "unreachable": []},
        [],
    ],
)
def test_contract_rejects_a_malformed_omitted(omitted: object) -> None:
    assert contract.validation_error(_valid_map(omitted=omitted)) is not None
