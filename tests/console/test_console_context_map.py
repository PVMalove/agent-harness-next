"""The `context_package.map` reply: the repo map a Context Package of a batch recorded — its seeds
by source, its files grouped by step of the recorded symbol graph with the kind and confidence of
the edge that reached each one, the files beyond the graph depth, the files the map left out and
why (schema version 5), the comparison with the general map of the same commit, the memory
pointers, the tier and the budgets — for the Repo Map tab of «Ход работы» and the task mode of
Repo Map. Read from ledger records and the general map cache only; nothing is written."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import cast

from harness.console.backend import composition
from harness.console.backend.api.protocol.screens import respond
from harness.console.backend.api.schemas import REPLIES, PagedReply
from harness.console.backend.infrastructure.batch_git import read_context_map
from harness.console.kernel.protocol import MESSAGE_LIMIT
from harness.console.kernel.repo_map import MapFile, RepoMapView, parse_map
from harness.token_estimator import estimate_tokens

from ._console_repo_map_fixture import map_payload

BATCH = "batch-1"
EMPTY: dict[str, list[str]] = {
    "imports": [],
    "imported_by": [],
    "references": [],
    "referenced_by": [],
}
GRAPH = {
    "a.py": {**EMPTY, "imports": ["b.py"]},
    "t.py": {**EMPTY, "imports": ["a.py"]},
    "b.py": {**EMPTY, "imported_by": ["a.py"], "imports": ["c.py"]},
    "c.py": {**EMPTY, "imported_by": ["b.py"], "references": ["far.py"]},
}
MEMORY = {
    "status": "ok",
    "diagnostic": "",
    "pointers": [
        {
            "path": "docs/adr/0008.md",
            "source_type": "adr",
            "title": "Repo Map",
            "inclusion_reason": "literal relevance",
            "source_hash": "x",
        }
    ],
}


def no_general_map(repo: Path, commit: str) -> RepoMapView | None:
    """The general map reader of a project whose cache holds no map."""
    return None


def general_map(paths: list[str]) -> RepoMapView:
    """A cached general map of a full commit that lists `paths`."""
    view = parse_map(map_payload("c" * 40), origin="кэш")
    assert not isinstance(view, str)
    return replace(
        view, files=tuple(MapFile(path, (), "ok") for path in paths), built_at=1.5e9
    )


def read(repo: Path, batch: str, dispatch: str) -> dict[str, object] | None:
    return read_context_map(repo, batch, dispatch, general_map=no_general_map)


def _record(state: Path, path: str, value: dict[str, object]) -> None:
    target = state / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value), encoding="utf-8")


def _project(tmp_path: Path) -> Path:
    state = tmp_path / ".harness/orchestration/state"
    _record(
        state,
        f"batches/{BATCH}.json",
        {
            "batch_id": BATCH,
            "state": "active",
            "repo_map_policy": {"max_tokens": 4000},
            "dispatches": [
                {"dispatch_id": "d-dev", "role": "developer"},
                {"dispatch_id": "d-qa", "role": "qa"},
            ],
            "context_packages": [
                {"context_package_id": "cp-old", "candidate_commit": "c0"},
                {"context_package_id": "cp-new", "candidate_commit": "c1"},
            ],
        },
    )
    _record(
        state,
        "dispatches/d-dev.json",
        {
            "dispatch_id": "d-dev",
            "role": "developer",
            "state": "reported",
            "context_package_id": "cp-old",
        },
    )
    _record(
        state,
        "dispatches/d-qa.json",
        {"dispatch_id": "d-qa", "role": "qa", "state": "working"},
    )
    for package_id, commit in (("cp-old", "c0"), ("cp-new", "c1")):
        _record(
            state,
            f"context-packages/{package_id}.json",
            {
                "context_package_id": package_id,
                "batch_id": BATCH,
                "base_commit": "b0",
                "candidate_commit": commit,
                "created_at": "2026-12-01T00:00:00+00:00",
                "schema_version": 3,
                "estimated_tokens": 1200,
                "size_bytes": 4800,
                "starting_files": [
                    {
                        "path": "a.py",
                        "reason": "changed in diff (modified)",
                        "utility_score": 8,
                    },
                    {
                        "path": "t.py",
                        "reason": "explicit read input at pinned snapshot",
                        "utility_score": 11,
                    },
                ],
                "symbol_graph": GRAPH,
                "related_tests": ["t.py"],
                "memory": MEMORY,
                "parser": "bundle",
                "parser_provenance": {
                    "tier": "full",
                    "parser": "bundle",
                    "degradation_reason": "parser bundle applied",
                },
            },
        )
    return tmp_path


def test_the_map_of_a_dispatch_groups_its_files_by_graph_step(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    before = sorted(path.stat().st_mtime_ns for path in repo.rglob("*.json"))

    payload = read(repo, BATCH, "d-dev")

    assert payload is not None
    assert sorted(path.stat().st_mtime_ns for path in repo.rglob("*.json")) == before
    assert {
        key: payload[key]
        for key in (
            "batch_id",
            "dispatch_id",
            "role",
            "context_package_id",
            "base_commit",
            "candidate_commit",
            "created_at",
            "schema_version",
            "tier",
            "parser",
            "degradation_reason",
        )
    } == {
        "batch_id": BATCH,
        "dispatch_id": "d-dev",
        "role": "developer",
        "context_package_id": "cp-old",
        "base_commit": "b0",
        "candidate_commit": "c0",
        "created_at": "2026-12-01T00:00:00+00:00",
        "schema_version": 3,
        "tier": "full",
        "parser": "bundle",
        "degradation_reason": "parser bundle applied",
    }
    assert payload["seeds"] == {"changed": 1, "required": 1, "memory": 1}
    assert payload["steps"] == [
        {
            "step": 0,
            "files": [
                {
                    "path": "a.py",
                    "seed": "changed",
                    "reason": "changed in diff (modified)",
                    "via": None,
                    "utility_score": 8,
                },
                {
                    "path": "t.py",
                    "seed": "required",
                    "reason": "explicit read input at pinned snapshot",
                    "via": None,
                    "utility_score": None,
                },
            ],
        },
        {
            "step": 1,
            "files": [
                {
                    "path": "b.py",
                    "seed": None,
                    "reason": None,
                    "via": {
                        "path": "a.py",
                        "edge": "imports",
                        "kind": "import",
                        "confidence": "high",
                    },
                    "utility_score": None,
                },
            ],
        },
        {
            "step": 2,
            "files": [
                {
                    "path": "c.py",
                    "seed": None,
                    "reason": None,
                    "via": {
                        "path": "b.py",
                        "edge": "imports",
                        "kind": "import",
                        "confidence": "high",
                    },
                    "utility_score": None,
                },
            ],
        },
    ]
    # Schema version 3 records no reference kind: its confidence is unknown.
    assert payload["outside"] == [
        {
            "path": "far.py",
            "via": {
                "path": "c.py",
                "edge": "references",
                "kind": "name-ref",
                "confidence": "unknown",
            },
        }
    ]
    assert payload["outside_truncated"] is False
    assert payload["edge_confidence"] == {
        "high": 3,
        "medium": 0,
        "low": 0,
        "unknown": 1,
    }
    assert (payload["selection"], payload["excluded"], payload["general"]) == (
        None,
        [],
        None,
    )
    assert payload["related_tests"] == ["t.py"]
    assert payload["memory"] == {
        "status": "ok",
        "diagnostic": "",
        "pointers": [
            {
                "path": "docs/adr/0008.md",
                "source_type": "adr",
                "title": "Repo Map",
                "inclusion_reason": "literal relevance",
            }
        ],
    }
    assert payload["budgets"] == {
        "repo_map_max_tokens": 4000,
        "repo_map_tokens": None,
        "package_max_tokens": None,
        "map_tokens": estimate_tokens(
            json.dumps(GRAPH, ensure_ascii=False, sort_keys=True)
        ),
        "memory_tokens": estimate_tokens(
            json.dumps(MEMORY, ensure_ascii=False, sort_keys=True)
        ),
        "package_tokens": 1200,
        "package_bytes": 4800,
        "symbol_graph_depth": None,
        "memory_max_tokens": None,
    }


def test_an_empty_dispatch_selects_the_newest_package_and_unknown_ones_are_absent(
    tmp_path: Path,
) -> None:
    repo = _project(tmp_path)

    newest = read(repo, BATCH, "")

    assert newest is not None
    assert (newest["context_package_id"], newest["dispatch_id"], newest["role"]) == (
        "cp-new",
        None,
        None,
    )
    assert read(repo, BATCH, "d-qa") is None  # no package recorded
    assert read(repo, BATCH, "d-other") is None  # not a dispatch of the batch
    assert read(repo, "batch-2", "") is None
    assert read(repo, "../x", "") is None


def test_the_reply_is_one_uncached_page(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    service = composition.screen_service(
        repo, context_map=partial(read_context_map, general_map=no_general_map)
    )

    async def ask(request: dict[str, object]) -> dict[str, object]:
        raw = await respond(json.dumps({"id": 4, **request}), service)
        assert len(raw.encode("utf-8")) < MESSAGE_LIMIT
        return cast(dict[str, object], json.loads(raw))

    reply = asyncio.run(
        ask({"type": "context_package.map", "batch": BATCH, "dispatch_id": "d-dev"})
    )
    newest = asyncio.run(ask({"type": "context_package.map", "batch": BATCH}))
    missing = asyncio.run(
        ask({"type": "context_package.map", "batch": BATCH, "dispatch_id": "d-qa"})
    )
    malformed = asyncio.run(ask({"type": "context_package.map"}))

    assert isinstance(REPLIES.validate_python(reply), PagedReply)
    assert "cached" not in reply and reply["done"] is True
    assert json.loads(cast(str, reply["text"]))["context_package_id"] == "cp-old"
    assert json.loads(cast(str, newest["text"]))["context_package_id"] == "cp-new"
    assert cast(dict[str, object], missing["error"])["code"] == "not_found"
    assert cast(dict[str, object], malformed["error"])["code"] == "bad_request"


V5_GRAPH = {
    "a.py": {
        **EMPTY,
        "imports": ["b.py"],
        "references": ["c.py", "d.py"],
        "ambiguous_references": ["d.py"],
    },
    "b.py": {**EMPTY, "imported_by": ["a.py"]},
    "c.py": {**EMPTY, "referenced_by": ["a.py"], "references": ["far.py"]},
    "d.py": {**EMPTY, "referenced_by": ["a.py"], "ambiguous_referenced_by": ["a.py"]},
}
# A package recorded before the Repo Map named its reasons: every file outside the Repo Map was
# blamed on the budget, and `unreachable` counted the `no-path` files.
SELECTION = {
    "policy_allowed": 7,
    "policy_excluded": 2,
    "repo_map_files": 5,
    "included": 4,
    "budget_excluded": 2,
    "unreachable": 1,
    "excluded": [
        {"path": "big.py", "reason": "budget"},
        {"path": "huge.py", "reason": "budget"},
        {"path": "lone.py", "reason": "no-path"},
    ],
    "excluded_truncated": False,
    "symbol_graph_depth": 2,
    "memory_max_tokens": 1000,
}


# A package whose Repo Map named the reason of every file it left out.
REASONED_SELECTION = {
    "reasons_version": 2,
    "policy_allowed": 7,
    "policy_excluded": 2,
    "repo_map_files": 5,
    "repo_map_tokens": 3_900,
    "included": 4,
    "budget_excluded": 1,
    "unreachable": 1,
    "no_path": 1,
    "excluded": [
        {"path": "big.py", "reason": "budget"},
        {"path": "huge.py", "reason": "unreachable"},
        {"path": "lone.py", "reason": "no-path"},
    ],
    "excluded_truncated": False,
    "symbol_graph_depth": 2,
    "memory_max_tokens": 1000,
    "package_max_tokens": 80_000,
}


def v5_project(tmp_path: Path, selection: dict[str, object] = SELECTION) -> Path:
    """The project whose newest package (`cp-new`) is a schema version 5 record."""
    repo = _project(tmp_path)
    path = repo / ".harness/orchestration/state/context-packages/cp-new.json"
    package = json.loads(path.read_text(encoding="utf-8"))
    package.update(
        schema_version=5,
        candidate_commit="c" * 40,
        starting_files=[{"path": "a.py", "reason": "changed in diff (modified)"}],
        symbol_graph=V5_GRAPH,
        map_selection=selection,
    )
    path.write_text(json.dumps(package), encoding="utf-8")
    return repo


def test_a_v5_package_names_each_edge_confidence_and_the_files_left_out(
    tmp_path: Path,
) -> None:
    repo = v5_project(tmp_path)

    payload = read(repo, BATCH, "")

    assert payload is not None
    steps = payload["steps"]
    assert isinstance(steps, list)
    assert steps[1] == {
        "step": 1,
        "files": [
            {
                "path": "b.py",
                "seed": None,
                "reason": None,
                "via": {
                    "path": "a.py",
                    "edge": "imports",
                    "kind": "import",
                    "confidence": "high",
                },
                "utility_score": None,
            },
            {
                "path": "c.py",
                "seed": None,
                "reason": None,
                "via": {
                    "path": "a.py",
                    "edge": "references",
                    "kind": "unique-name-ref",
                    "confidence": "medium",
                },
                "utility_score": None,
            },
            {
                "path": "d.py",
                "seed": None,
                "reason": None,
                "via": {
                    "path": "a.py",
                    "edge": "references",
                    "kind": "ambiguous-name-ref",
                    "confidence": "low",
                },
                "utility_score": None,
            },
        ],
    }
    assert payload["outside"] == [
        {
            "path": "far.py",
            "via": {
                "path": "c.py",
                "edge": "references",
                "kind": "unique-name-ref",
                "confidence": "medium",
            },
        }
    ]
    assert payload["edge_confidence"] == {
        "high": 1,
        "medium": 2,
        "low": 1,
        "unknown": 0,
    }
    # An older package blamed every file outside the Repo Map on the budget: its reason is unknown,
    # and its `unreachable` counted the `no-path` files.
    assert payload["selection"] == {
        "policy_allowed": 7,
        "policy_excluded": 2,
        "repo_map_files": 5,
        "included": 4,
        "budget_excluded": None,
        "unreachable": None,
        "no_path": 1,
        "excluded_truncated": False,
    }
    assert payload["excluded"] == [{"path": "lone.py", "reason": "no-path"}]
    budgets = cast(dict[str, object], payload["budgets"])
    assert (budgets["symbol_graph_depth"], budgets["memory_max_tokens"]) == (2, 1000)
    assert (budgets["repo_map_tokens"], budgets["package_max_tokens"]) == (None, None)


def test_a_package_with_repo_map_reasons_serves_them_and_both_budgets(
    tmp_path: Path,
) -> None:
    repo = v5_project(tmp_path, REASONED_SELECTION)

    payload = read(repo, BATCH, "")

    assert payload is not None
    assert payload["selection"] == {
        "policy_allowed": 7,
        "policy_excluded": 2,
        "repo_map_files": 5,
        "included": 4,
        "budget_excluded": 1,
        "unreachable": 1,
        "no_path": 1,
        "excluded_truncated": False,
    }
    assert payload["excluded"] == REASONED_SELECTION["excluded"]
    budgets = cast(dict[str, object], payload["budgets"])
    assert budgets["repo_map_tokens"] == 3_900
    assert budgets["repo_map_max_tokens"] == 4000
    assert budgets["package_max_tokens"] == 80_000
    assert budgets["map_tokens"] == estimate_tokens(
        json.dumps(V5_GRAPH, ensure_ascii=False, sort_keys=True)
    )


def test_the_task_map_is_compared_with_the_general_map_of_its_commit(
    tmp_path: Path,
) -> None:
    repo = v5_project(tmp_path)
    asked: list[str] = []
    general = general_map(["a.py", "b.py", "z.py"])

    def lookup(project: Path, commit: str) -> RepoMapView | None:
        asked.append(commit)
        return general

    payload = read_context_map(repo, BATCH, "", general_map=lookup)

    assert payload is not None and asked == ["c" * 40]
    assert payload["general"] == {
        "commit": "c" * 40,
        "tier": "full",
        "built_at": "2017-07-14T02:40:00Z",
        "files": 3,
        "tokens": general.estimated_tokens,
        "both": 2,
        "task_only": 2,
        "general_only": 1,
        "task_only_paths": ["c.py", "d.py"],
        "general_only_paths": ["z.py"],
        "paths_truncated": False,
    }


def test_utility_score_validation_and_formatting() -> None:
    from harness.console.kernel.context_map import (
        format_utility_score,
        task_context_lines,
    )

    assert format_utility_score(8) == "8/10"
    assert format_utility_score(True) == "—"
    assert format_utility_score(0) == "—"
    assert format_utility_score(11) == "—"
    assert format_utility_score(None) == "—"

    lines = task_context_lines(
        {
            "context_package_id": "cp-1",
            "steps": [
                {
                    "step": 0,
                    "files": [
                        {
                            "path": "a.py",
                            "seed": "changed",
                            "reason": "r",
                            "utility_score": 9,
                        },
                        {
                            "path": "b.py",
                            "seed": "required",
                            "reason": "r",
                            "utility_score": None,
                        },
                    ],
                },
                {
                    "step": 1,
                    "files": [
                        {
                            "path": "c.py",
                            "via": {
                                "path": "a.py",
                                "edge": "imports",
                                "kind": "import",
                                "confidence": "high",
                            },
                            "utility_score": None,
                        }
                    ],
                },
            ],
        }
    )
    joined = "\n".join(lines)
    assert "a.py" in joined and "9/10" in joined
    assert "b.py" in joined and "—" in joined
    assert "c.py" in joined
