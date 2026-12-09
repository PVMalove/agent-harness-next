"""The repo map one Context Package recorded, for the «Repo Map» tab of «Ход работы» and the task
mode of the Repo Map screen. Pure: the ledger reads are the caller's
(`backend/infrastructure/batch_git.py`).

A Context Package records its starting files with the reason each was chosen, a symbol graph
built breadth-first from them to the configured depth (`context_builder._bounded_symbol_graph`:
imports, imported-by, references and referenced-by of every node), its memory pointers and the
parser provenance of the Repo Map it was built from. The step of a file is its distance from the
starting files over the recorded edges, found with the same breadth-first walk; the file it was
reached from and the edge are its `via`. A neighbour an edge names that the graph does not hold
lies beyond the graph depth: it is listed in `outside`.

The package does not record the edge confidence of a reference, the files the Repo Map left out
for its budget or policy, the depth it was built with, seeds taken from the ticket text, or the
memory budget, so none of them is served. The token figures are estimates of the recorded
sections with the harness estimator; the Repo Map budget is the batch's pinned
`repo_map_policy.max_tokens`."""

from __future__ import annotations

import json
from collections.abc import Mapping

from harness.token_estimator import estimate_tokens

# The edge lists of a symbol graph node, in the order a `via` edge is chosen.
EDGES = ("imports", "imported_by", "references", "referenced_by")
OUTSIDE_LIMIT = 200
# Starting-file reasons of `context_builder` by prefix, and the seed source each one names.
SEED_SOURCES = (
    ("changed in diff", "changed"),
    ("explicit read input", "required"),
    ("role preflight seed", "preflight"),
    ("imports changed file", "neighbour"),
    ("imported by changed file", "neighbour"),
)
_POINTER_KEYS = ("path", "source_type", "title", "inclusion_reason")


def seed_source(reason: str) -> str:
    """The seed source a starting-file reason names; `other` for an unknown reason."""
    for prefix, source in SEED_SOURCES:
        if reason.startswith(prefix):
            return source
    return "other"


def _object(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _tokens(value: object) -> int:
    return estimate_tokens(json.dumps(value, ensure_ascii=False, sort_keys=True))


def _walk(
    graph: Mapping[str, Mapping[str, object]], seeds: list[str]
) -> tuple[dict[str, int], dict[str, dict[str, str]], list[dict[str, object]]]:
    """Steps and `via` of every reachable node, and the neighbours outside the graph."""
    steps = {seed: 0 for seed in seeds}
    via: dict[str, dict[str, str]] = {}
    outside: dict[str, dict[str, str]] = {}
    frontier = list(seeds)
    step = 0
    while frontier:
        step += 1
        reached: list[str] = []
        for node in sorted(frontier):
            for edge in EDGES:
                targets = _object(graph.get(node)).get(edge)
                for target in sorted(str(item) for item in _list(targets)):
                    if target in steps:
                        continue
                    if target not in graph:
                        outside.setdefault(target, {"path": node, "edge": edge})
                        continue
                    steps[target] = step
                    via[target] = {"path": node, "edge": edge}
                    reached.append(target)
        frontier = reached
    return steps, via, [{"path": path, "via": outside[path]} for path in sorted(outside)]


def map_payload(
    batch: Mapping[str, object],
    package: Mapping[str, object],
    dispatch: Mapping[str, object] | None,
) -> dict[str, object]:
    """The `context_package.map` facts of `package`, selected for `dispatch` or for the batch."""
    raw_graph = _object(package.get("symbol_graph"))
    graph = {path: _object(node) for path, node in raw_graph.items()}
    starting = [
        item for item in _list(package.get("starting_files")) if isinstance(item, Mapping)
    ]
    reasons = {
        str(item["path"]): str(item.get("reason") or "")
        for item in starting
        if isinstance(item.get("path"), str)
    }
    steps, via, outside = _walk(graph, list(reasons))
    for path in graph:
        steps.setdefault(path, -1)
    grouped: dict[int, list[dict[str, object]]] = {}
    for path in sorted(steps):
        reason = reasons.get(path)
        grouped.setdefault(steps[path], []).append(
            {
                "path": path,
                "seed": seed_source(reason) if reason is not None else None,
                "reason": reason,
                "via": via.get(path),
            }
        )
    memory = _object(package.get("memory"))
    pointers = [
        {key: pointer.get(key) for key in _POINTER_KEYS}
        for pointer in _list(memory.get("pointers"))
        if isinstance(pointer, Mapping)
    ]
    seeds: dict[str, int] = {}
    for reason in reasons.values():
        source = seed_source(reason)
        seeds[source] = seeds.get(source, 0) + 1
    if pointers:
        seeds["memory"] = len(pointers)
    provenance = _object(package.get("parser_provenance"))
    policy = _object(batch.get("repo_map_policy"))
    max_tokens = policy.get("max_tokens")
    return {
        "batch_id": _text(batch.get("batch_id")),
        "dispatch_id": _text(dispatch.get("dispatch_id")) if dispatch is not None else None,
        "role": _text(dispatch.get("role")) if dispatch is not None else None,
        "context_package_id": _text(package.get("context_package_id")),
        "base_commit": _text(package.get("base_commit")),
        "candidate_commit": _text(package.get("candidate_commit")),
        "created_at": _text(package.get("created_at")),
        "schema_version": package.get("schema_version"),
        "tier": _text(provenance.get("tier")),
        "parser": _text(provenance.get("parser")) or _text(package.get("parser")),
        "degradation_reason": _text(provenance.get("degradation_reason")),
        "seeds": seeds,
        # Step -1 holds a node the walk from the starting files never reaches.
        "steps": [{"step": step, "files": grouped[step]} for step in sorted(grouped)],
        "outside": outside[:OUTSIDE_LIMIT],
        "outside_truncated": len(outside) > OUTSIDE_LIMIT,
        "related_tests": [
            path for path in _list(package.get("related_tests")) if isinstance(path, str)
        ],
        "memory": {
            "status": _text(memory.get("status")),
            "diagnostic": memory.get("diagnostic") if isinstance(memory.get("diagnostic"), str) else None,
            "pointers": pointers,
        },
        "budgets": {
            "repo_map_max_tokens": max_tokens if isinstance(max_tokens, int) else None,
            "map_tokens": _tokens(dict(raw_graph)),
            "memory_tokens": _tokens(dict(memory)) if memory else 0,
            "package_tokens": package.get("estimated_tokens"),
            "package_bytes": package.get("size_bytes"),
        },
    }
