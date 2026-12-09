"""The `context_package.map` reply: the repo map a Context Package of a batch recorded — its seeds
by source, its files grouped by step of the recorded symbol graph, the files beyond the graph
depth, the memory pointers, the tier and the budgets — for the Repo Map tab of «Ход работы» and
the task mode of Repo Map. Read from ledger records only; nothing is written."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import cast

from harness.console.backend import composition
from harness.console.backend.api.protocol.screens import respond
from harness.console.backend.api.schemas import REPLIES, PagedReply
from harness.console.backend.infrastructure.batch_git import read_context_map
from harness.console.kernel.protocol import MESSAGE_LIMIT
from harness.token_estimator import estimate_tokens

BATCH = "batch-1"
EMPTY: dict[str, list[str]] = {
    "imports": [], "imported_by": [], "references": [], "referenced_by": [],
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
        {"path": "docs/adr/0008.md", "source_type": "adr", "title": "Repo Map",
         "inclusion_reason": "literal relevance", "source_hash": "x"}
    ],
}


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
    _record(state, "dispatches/d-dev.json",
            {"dispatch_id": "d-dev", "role": "developer", "state": "reported",
             "context_package_id": "cp-old"})
    _record(state, "dispatches/d-qa.json",
            {"dispatch_id": "d-qa", "role": "qa", "state": "working"})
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
                    {"path": "a.py", "reason": "changed in diff (modified)"},
                    {"path": "t.py", "reason": "explicit read input at pinned snapshot"},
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

    payload = read_context_map(repo, BATCH, "d-dev")

    assert payload is not None
    assert sorted(path.stat().st_mtime_ns for path in repo.rglob("*.json")) == before
    assert {key: payload[key] for key in (
        "batch_id", "dispatch_id", "role", "context_package_id", "base_commit",
        "candidate_commit", "created_at", "schema_version", "tier", "parser",
        "degradation_reason",
    )} == {
        "batch_id": BATCH, "dispatch_id": "d-dev", "role": "developer",
        "context_package_id": "cp-old", "base_commit": "b0", "candidate_commit": "c0",
        "created_at": "2026-12-01T00:00:00+00:00", "schema_version": 3, "tier": "full",
        "parser": "bundle", "degradation_reason": "parser bundle applied",
    }
    assert payload["seeds"] == {"changed": 1, "required": 1, "memory": 1}
    assert payload["steps"] == [
        {"step": 0, "files": [
            {"path": "a.py", "seed": "changed", "reason": "changed in diff (modified)", "via": None},
            {"path": "t.py", "seed": "required", "reason": "explicit read input at pinned snapshot",
             "via": None},
        ]},
        {"step": 1, "files": [
            {"path": "b.py", "seed": None, "reason": None, "via": {"path": "a.py", "edge": "imports"}},
        ]},
        {"step": 2, "files": [
            {"path": "c.py", "seed": None, "reason": None, "via": {"path": "b.py", "edge": "imports"}},
        ]},
    ]
    assert payload["outside"] == [{"path": "far.py", "via": {"path": "c.py", "edge": "references"}}]
    assert payload["outside_truncated"] is False
    assert payload["related_tests"] == ["t.py"]
    assert payload["memory"] == {
        "status": "ok",
        "diagnostic": "",
        "pointers": [{"path": "docs/adr/0008.md", "source_type": "adr", "title": "Repo Map",
                      "inclusion_reason": "literal relevance"}],
    }
    assert payload["budgets"] == {
        "repo_map_max_tokens": 4000,
        "map_tokens": estimate_tokens(json.dumps(GRAPH, ensure_ascii=False, sort_keys=True)),
        "memory_tokens": estimate_tokens(json.dumps(MEMORY, ensure_ascii=False, sort_keys=True)),
        "package_tokens": 1200,
        "package_bytes": 4800,
    }


def test_an_empty_dispatch_selects_the_newest_package_and_unknown_ones_are_absent(
    tmp_path: Path,
) -> None:
    repo = _project(tmp_path)

    newest = read_context_map(repo, BATCH, "")

    assert newest is not None
    assert (newest["context_package_id"], newest["dispatch_id"], newest["role"]) == (
        "cp-new", None, None,
    )
    assert read_context_map(repo, BATCH, "d-qa") is None  # no package recorded
    assert read_context_map(repo, BATCH, "d-other") is None  # not a dispatch of the batch
    assert read_context_map(repo, "batch-2", "") is None
    assert read_context_map(repo, "../x", "") is None


def test_the_reply_is_one_uncached_page(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    service = composition.screen_service(repo)

    async def ask(request: dict[str, object]) -> dict[str, object]:
        raw = await respond(json.dumps({"id": 4, **request}), service)
        assert len(raw.encode("utf-8")) < MESSAGE_LIMIT
        return cast(dict[str, object], json.loads(raw))

    reply = asyncio.run(ask({"type": "context_package.map", "batch": BATCH, "dispatch_id": "d-dev"}))
    newest = asyncio.run(ask({"type": "context_package.map", "batch": BATCH}))
    missing = asyncio.run(ask({"type": "context_package.map", "batch": BATCH, "dispatch_id": "d-qa"}))
    malformed = asyncio.run(ask({"type": "context_package.map"}))

    assert isinstance(REPLIES.validate_python(reply), PagedReply)
    assert "cached" not in reply and reply["done"] is True
    assert json.loads(cast(str, reply["text"]))["context_package_id"] == "cp-old"
    assert json.loads(cast(str, newest["text"]))["context_package_id"] == "cp-new"
    assert cast(dict[str, object], missing["error"])["code"] == "not_found"
    assert cast(dict[str, object], malformed["error"])["code"] == "bad_request"
