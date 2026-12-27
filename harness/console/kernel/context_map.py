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

Every `via` names the kind and confidence of its edge: an import is `import`/`high`. Since schema
version 5 a node lists its `ambiguous-name-ref` references (`low`) in `ambiguous_references` and
`ambiguous_referenced_by`, and any other reference is `unique-name-ref`/`medium`; an older package
records no reference kind, so its reference is `name-ref`/`unknown`. A version 5 package also
records `map_selection`: the policy-allowed files the task map left out with the reason (`budget`
and `unreachable` as the Repo Map named them, `no-path`), exact counts, the graph depth, the memory
budget, the Repo Map's own token estimate (`repo_map_tokens`) and the package budget; for an older
package these are empty or null, and a package recorded before the Repo Map named its reasons has
unknown budget and unreachable counts. The files the policy itself excludes are only counted.

`general` compares the files of the recorded graph with the general map (built without seeds) the
Repo Map cache holds for the package's candidate commit; null when there is none. Seeds taken from
the ticket text are not recorded, so none is served. `map_tokens` and `memory_tokens` are estimates
of the recorded sections with the harness estimator; `map_tokens` (the symbol graph) is measured
against the package budget `package_max_tokens`, and the Repo Map's `repo_map_tokens` against the
batch's pinned `repo_map_policy.max_tokens`."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime

from harness.token_estimator import estimate_tokens

from .repo_map import RepoMapView

# The edge lists of a symbol graph node, in the order a `via` edge is chosen.
EDGES = ("imports", "imported_by", "references", "referenced_by")
OUTSIDE_LIMIT = 200
# At most this many paths of each side of the general map comparison are named.
COMPARE_LIMIT = 100
CONFIDENCES = ("high", "medium", "low", "unknown")
# The schema version since which a symbol graph node names its low-confidence references.
CONFIDENCE_SCHEMA_VERSION = 5
# The `map_selection.reasons_version` since which `budget` and `unreachable` are the Repo Map's own
# reasons (`context_builder.MAP_SELECTION_REASONS_VERSION`).
REASONS_VERSION = 2
_LOW_LISTS = {
    "references": "ambiguous_references",
    "referenced_by": "ambiguous_referenced_by",
}
_SELECTION_COUNTS = (
    "policy_allowed",
    "policy_excluded",
    "repo_map_files",
    "included",
    "budget_excluded",
    "unreachable",
    "no_path",
)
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


def _edge_kind(
    graph: Mapping[str, Mapping[str, object]],
    node: str,
    edge: str,
    target: str,
    typed: bool,
) -> tuple[str, str]:
    """Kind and confidence of the edge `edge` of `node` that names `target`."""
    if edge in ("imports", "imported_by"):
        return "import", "high"
    if not typed:
        return "name-ref", "unknown"
    low = _list(_object(graph.get(node)).get(_LOW_LISTS[edge]))
    return (
        ("ambiguous-name-ref", "low")
        if target in low
        else ("unique-name-ref", "medium")
    )


def _walk(
    graph: Mapping[str, Mapping[str, object]], seeds: list[str], typed: bool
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
                    kind, confidence = _edge_kind(graph, node, edge, target, typed)
                    found = {
                        "path": node,
                        "edge": edge,
                        "kind": kind,
                        "confidence": confidence,
                    }
                    if target not in graph:
                        outside.setdefault(target, found)
                        continue
                    steps[target] = step
                    via[target] = found
                    reached.append(target)
        frontier = reached
    return (
        steps,
        via,
        [{"path": path, "via": outside[path]} for path in sorted(outside)],
    )


def _edge_confidence(
    graph: Mapping[str, Mapping[str, object]], typed: bool
) -> dict[str, int]:
    """How many distinct recorded edges have each confidence; an edge is named by both its ends
    when both are nodes, and counted once."""
    edges: dict[tuple[str, str, str], str] = {}
    for node, fields in graph.items():
        for edge in EDGES:
            for target in (str(item) for item in _list(fields.get(edge))):
                outgoing = edge in ("imports", "references")
                source, sink = (node, target) if outgoing else (target, node)
                family = "import" if edge in ("imports", "imported_by") else "ref"
                kind = _edge_kind(graph, node, edge, target, typed)[1]
                edges.setdefault((source, sink, family), kind)
    counts = dict.fromkeys(CONFIDENCES, 0)
    for confidence in edges.values():
        counts[confidence] += 1
    return counts


def _selection(
    package: Mapping[str, object],
) -> tuple[dict[str, object] | None, list[dict[str, object]]]:
    """The recorded counts of `map_selection` and its excluded files; None and [] before v5.

    A package recorded before `REASONS_VERSION` blamed every file outside the Repo Map on the
    budget, and its `unreachable` counted the `no-path` files. Its budget and unreachable counts are
    unknown (None), its `budget` entries are dropped, and its `unreachable` is served as `no_path`."""
    recorded = package.get("map_selection")
    if not isinstance(recorded, Mapping) or not recorded:
        return None, []
    reasoned = recorded.get("reasons_version") == REASONS_VERSION
    if not reasoned:
        recorded = {
            **recorded,
            "budget_excluded": None,
            "unreachable": None,
            "no_path": recorded.get("unreachable"),
        }
    counts: dict[str, object] = {
        key: recorded.get(key) if isinstance(recorded.get(key), int) else None
        for key in _SELECTION_COUNTS
    }
    counts["excluded_truncated"] = recorded.get("excluded_truncated") is True
    excluded: list[dict[str, object]] = [
        {"path": item["path"], "reason": item["reason"]}
        for item in _list(recorded.get("excluded"))
        if isinstance(item, Mapping)
        and isinstance(item.get("path"), str)
        and isinstance(item.get("reason"), str)
        and (reasoned or item["reason"] != "budget")
    ]
    return counts, excluded


def _general(task: set[str], general: RepoMapView | None) -> dict[str, object] | None:
    """The task map's files against the general map of the same commit."""
    if general is None:
        return None
    files = {item.path for item in general.files}
    task_only, general_only = sorted(task - files), sorted(files - task)
    return {
        "commit": general.commit,
        "tier": general.tier,
        "built_at": None
        if general.built_at is None
        else datetime.fromtimestamp(general.built_at, UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "files": len(files),
        "tokens": general.estimated_tokens,
        "both": len(task & files),
        "task_only": len(task_only),
        "general_only": len(general_only),
        "task_only_paths": task_only[:COMPARE_LIMIT],
        "general_only_paths": general_only[:COMPARE_LIMIT],
        "paths_truncated": max(len(task_only), len(general_only)) > COMPARE_LIMIT,
    }


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _utility_score(value: object) -> int | None:
    """Return a validated starting-file utility_score in 1..10, or None."""
    parsed = _int(value)
    return parsed if parsed is not None and 1 <= parsed <= 10 else None


def format_utility_score(value: object) -> str:
    """Render a starting-file utility_score as `N/10` or `—` when absent/invalid."""
    score = _utility_score(value)
    return f"{score}/10" if score is not None else "—"


def task_context_lines(payload: Mapping[str, object]) -> list[str]:
    """Format a `context_package.map` payload as plain lines with utility_score badges."""
    pkg = _text(payload.get("context_package_id")) or "—"
    role = _text(payload.get("role")) or "—"
    tier = _text(payload.get("tier")) or "—"
    lines = [f"Context Package: {pkg} · роль: {role} · tier: {tier}"]
    raw_steps = sorted(
        (
            item
            for item in _list(payload.get("steps"))
            if isinstance(item, Mapping) and _int(item.get("step")) is not None
        ),
        key=lambda item: int(item["step"]),
    )
    for step_item in raw_steps:
        step_num = int(step_item["step"])
        if step_num < 0:
            continue
        header = "Seeds · шаг 0" if step_num == 0 else f"Шаг {step_num}"
        lines.append("")
        lines.append(f"{header}:")
        for file_item in _list(step_item.get("files")):
            if not isinstance(file_item, Mapping):
                continue
            path = str(file_item.get("path") or "—")
            score_text = format_utility_score(file_item.get("utility_score"))
            reason = _text(file_item.get("reason"))
            via = file_item.get("via")
            if reason:
                detail = reason
            elif isinstance(via, Mapping):
                detail = f"{via.get('kind', '')} {via.get('path', '')} · {via.get('confidence', '')}".strip()
            else:
                detail = ""
            suffix = f" · {detail}" if detail else ""
            lines.append(f"  [{score_text}] {path}{suffix}")
    return lines


def map_payload(
    batch: Mapping[str, object],
    package: Mapping[str, object],
    dispatch: Mapping[str, object] | None,
    general: RepoMapView | None = None,
) -> dict[str, object]:
    """The `context_package.map` facts of `package`, selected for `dispatch` or for the batch;
    `general` is the cached general map of the package's candidate commit, if any."""
    raw_graph = _object(package.get("symbol_graph"))
    graph = {path: _object(node) for path, node in raw_graph.items()}
    version = _int(package.get("schema_version"))
    typed = version is not None and version >= CONFIDENCE_SCHEMA_VERSION
    starting = [
        item
        for item in _list(package.get("starting_files"))
        if isinstance(item, Mapping)
    ]
    reasons = {
        str(item["path"]): str(item.get("reason") or "")
        for item in starting
        if isinstance(item.get("path"), str)
    }
    scores = {
        str(item["path"]): _utility_score(item.get("utility_score"))
        for item in starting
        if isinstance(item.get("path"), str)
    }
    steps, via, outside = _walk(graph, list(reasons), typed)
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
                "utility_score": scores.get(path),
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
    selection, excluded = _selection(package)
    recorded = _object(package.get("map_selection"))
    return {
        "batch_id": _text(batch.get("batch_id")),
        "dispatch_id": _text(dispatch.get("dispatch_id"))
        if dispatch is not None
        else None,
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
        "edge_confidence": _edge_confidence(graph, typed),
        "selection": selection,
        "excluded": excluded,
        "general": _general(set(graph), general),
        "related_tests": [
            path
            for path in _list(package.get("related_tests"))
            if isinstance(path, str)
        ],
        "memory": {
            "status": _text(memory.get("status")),
            "diagnostic": memory.get("diagnostic")
            if isinstance(memory.get("diagnostic"), str)
            else None,
            "pointers": pointers,
        },
        "budgets": {
            "repo_map_max_tokens": max_tokens if isinstance(max_tokens, int) else None,
            "repo_map_tokens": _int(recorded.get("repo_map_tokens")),
            "package_max_tokens": _int(recorded.get("package_max_tokens")),
            "map_tokens": _tokens(dict(raw_graph)),
            "memory_tokens": _tokens(dict(memory)) if memory else 0,
            "package_tokens": package.get("estimated_tokens"),
            "package_bytes": package.get("size_bytes"),
            "symbol_graph_depth": _int(recorded.get("symbol_graph_depth")),
            "memory_max_tokens": _int(recorded.get("memory_max_tokens")),
        },
    }
