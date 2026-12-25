"""Context Packages: the bounded evidence a role is given instead of the whole repository.

A package pins the diff, starting files, symbol graph and related tests to one base/candidate pair,
hashes every included file, and is registered as an immutable record so a brief can reference it
without the package changing underneath it.
"""

from __future__ import annotations

import argparse
import hashlib
import uuid
from dataclasses import asdict
from pathlib import Path, PurePosixPath

from harness.context_builder.context_builder import (
    ContextPackageError,
    build_context_package,
    project_standards,
)
from harness.memory.index import context as memory_context
from harness.memory.search import search_candidates, degraded
from harness.orchestration.core import config as core_config
from harness.orchestration.core import utils
from harness.orchestration.core.config import (
    _context_package_policy,
    _reject_sensitive,
)
from harness.orchestration.core.git_utils import (
    _candidate_commit,
)
from harness.orchestration.core.utils import (
    CoordinatorError,
    JsonObject,
    _canonical,
    _repo,
    _safe_id,
)
from harness.orchestration.ledger.ledger_ops import (
    _ledger_lock,
    _load_batch,
    _load_context_package,
    _load_dispatch,
    _replace_record,
    _state_root,
    _write_record,
    read_state,
)
from harness.orchestration.ledger.lifecycle import (
    BatchRecord,
    ContextPackageRecord,
    LifecycleLedger,
)
from harness.orchestration.workflow.history import (
    _current_developer_candidate,
    _reusable_context_package,
    _validate_batch_integrity,
    _validate_context_package,
)
from harness.orchestration.workflow.models import ContextPackageSummaryView


def summarize_context_package(package: JsonObject) -> ContextPackageSummaryView:
    """Return a typed summary view for a registered Context Package record."""
    return ContextPackageSummaryView.from_package(package)


def show_context_package(args: argparse.Namespace) -> JsonObject:
    """Read the package pinned to the immutable dispatch, including historical dispatches."""
    repo = _repo(args)
    root = _state_root(args, repo)
    with read_state(LifecycleLedger(root), repo):
        dispatch = _load_dispatch(root, args.dispatch)
        package_id = dispatch.get("context_package_id")
        if not isinstance(package_id, str):
            raise CoordinatorError(
                "dispatch has no pinned Context Package",
                remedy="use a dispatch that references a Context Package",
            )
        batch = _load_batch(root, dispatch["batch_id"])
        package = _load_context_package(root, package_id)
        _validate_context_package(root, batch, package)
        recorded_hash = hashlib.sha256(_canonical(package).encode("utf-8")).hexdigest()
        if recorded_hash != dispatch.get("context_package_sha256"):
            raise CoordinatorError(
                "dispatch Context Package hash does not match its immutable package",
                remedy="inspect ledger integrity before using this package",
            )
        if package.get("standards"):
            package = {
                **package,
                "standards": project_standards(package["standards"], dispatch["role"]),
            }
        section = args.section
        if section:
            if section not in package:
                raise CoordinatorError(
                    f"pinned Context Package has no section named {section!r}",
                    remedy="use a field present in the pinned package",
                )
            return {"context_package_id": package_id, section: package[section]}
        return package


def _task_seed_paths(root: Path, batch: JsonObject) -> list[str]:
    """The task seeds of the batch's shared package, in brief order (issue #1425).

    After an accepted architect report with ``context_seeds``: the literal
    ``commit_plan[].expected_paths`` in entry order, then ``context_seeds.paths``. A glob entry
    such as ``tests/**`` names no file and is not a seed. Otherwise the preflight
    ``expected_files``, so a batch without ``context_seeds`` keeps its earlier package.
    """
    from harness.orchestration.core.constants import ACCEPTED_DECISIONS
    from harness.orchestration.workflow import commit_plan as plan_rules
    from harness.orchestration.workflow.history import _pending_report

    for item in plan_rules.decided_entries(
        batch, plan_rules.planning_role(batch), ACCEPTED_DECISIONS
    ):
        seeds = _pending_report(root, batch, item).get("context_seeds")
        if not isinstance(seeds, dict):
            break
        planned = [
            path
            for entry in batch.get("commit_plan", [])
            for path in entry.get("expected_paths", [])
            if isinstance(path, str) and not any(char in path for char in "*?[")
        ]
        return list(dict.fromkeys([*planned, *seeds["paths"]]))
    scope = batch.get("scope_preflight")
    expected_files = scope.get("expected_files", []) if isinstance(scope, dict) else []
    return [path for path in expected_files if isinstance(path, str)]


def _persist_context_package(
    repo: Path,
    root: Path,
    ledger: LifecycleLedger,
    batch: JsonObject,
    *,
    role: str,
    snapshot: str,
    inclusion_reason: str,
    min_starting_files: int = 1,
    max_starting_files: int | None = None,
    max_package_size_bytes: int | None = None,
    max_package_tokens: int | None = None,
    symbol_graph_depth: int | None = None,
    max_related_tests: int | None = None,
    no_memory: bool = False,
    starting_files: list[str] | None = None,
) -> JsonObject:
    """Build once and register a reusable Context Package for one pinned diff."""
    package_base = batch.get("integration_base_commit") or batch["base_commit"]
    goal = batch.get("goal", "")
    dod = batch.get("definition_of_done", [])
    query = "\n".join([goal, *dod])
    try:
        _, _, memory_policy = memory_context(repo)
        mode = "enabled" if memory_policy.active else "disabled"
    except ValueError:
        memory_policy = None
        mode = "disabled"
    if no_memory:
        mode = "bypass"
    identity = {
        "mode": mode,
        "query_input_hash": hashlib.sha256(
            _canonical({"goal": goal, "definition_of_done": dod}).encode("utf-8")
        ).hexdigest(),
        "selection_policy": "fts-type-quota-v1",
    }
    # The task seeds come first, the standard files after them; the seed set is part of the
    # package identity, so new seeds on the same snapshot build a new package.
    seed_files = list(
        dict.fromkeys(
            [
                *_task_seed_paths(root, batch),
                "AGENTS.md",
                "README.md",
                ".harness/orchestration/roles/common.md",
                ".harness/orchestration/contract.py",
            ]
        )
    )
    reusable = _reusable_context_package(
        repo, root, batch, package_base, snapshot, identity, seed_paths=seed_files
    )
    required = list(dict.fromkeys(starting_files or []))
    if any(
        not path
        or "\\" in path
        or PurePosixPath(path).is_absolute()
        or ".." in PurePosixPath(path).parts
        or PurePosixPath(path).as_posix() != path
        for path in required
    ):
        raise CoordinatorError(
            "an explicit starting file must be a canonical repository-relative path",
            remedy="pass --starting-file paths without absolute roots or parent traversal",
        )
    policy = _context_package_policy(core_config._config(repo))
    if max_starting_files is None:
        max_starting_files = policy["max_starting_files"]
    if len(required) > max_starting_files:
        raise CoordinatorError(
            "explicit starting files exceed max_starting_files",
            remedy="supply fewer starting files or approve a larger starting-file limit",
        )
    if reusable is not None and set(required).issubset(
        item["path"] for item in reusable["starting_files"]
    ):
        return reusable
    if role != "shared":
        raise CoordinatorError(
            "automatic Context Packages must be shared; role focus belongs in the immutable brief",
            remedy="remove role-specific focus from the shared Context Package; put it in the immutable dispatch brief instead",
        )
    # `max_package_tokens` is documented as an optional *stricter* ceiling (see coordinator_cli.py
    # --max-package-tokens help text). Silently honouring a caller-supplied value above the
    # project's configured budget is exactly how a review context package was pushed to ~130k
    # tokens against an 80k policy without any recorded decision; fail loudly instead.
    if max_package_tokens is not None and max_package_tokens > policy["max_tokens"]:
        raise CoordinatorError(
            f"--max-package-tokens={max_package_tokens} exceeds the configured "
            f"context_package_policy.max_tokens={policy['max_tokens']}; raise context_package_policy.max_tokens "
            "in project orchestration config instead of overriding it ad hoc per dispatch",
            remedy="raise context_package_policy.max_tokens in the project orchestration config instead of a per-dispatch override",
        )
    token_limit = (
        max_package_tokens if max_package_tokens is not None else policy["max_tokens"]
    )
    depth = (
        symbol_graph_depth
        if symbol_graph_depth is not None
        else policy["symbol_graph_depth"]
    )
    related_tests_cap = (
        max_related_tests
        if max_related_tests is not None
        else policy["max_related_tests"]
    )
    if mode == "bypass":
        memory = degraded("bypass", "memory bypassed by --no-memory")
    elif mode == "disabled":
        memory = degraded("disabled", "memory disabled or source allowlist empty")
    elif memory_policy is not None and memory_policy.min_similarity > 0:
        memory = degraded(
            "vector_threshold_unavailable",
            "cosine threshold requires a vector backend; use min_similarity=0 for BM25",
        )
    else:
        memory = search_candidates(repo, query)
    memory = {
        **memory,
        "diagnostic": memory.get("diagnostic", ""),
        "identity": identity,
    }
    memory_covers_adr = (
        mode != "bypass"
        and memory_policy is not None
        and memory_policy.active
        and "adr" in memory_policy.source_types
    )
    try:
        built = build_context_package(
            repo,
            package_base,
            snapshot,
            symbol_graph_depth=depth,
            min_starting_files=min_starting_files,
            max_starting_files=max_starting_files,
            max_package_size_bytes=max_package_size_bytes,
            max_package_tokens=token_limit,
            max_related_tests=related_tests_cap,
            seed_paths=seed_files,
            required_paths=required,
            section_index_min_tokens=policy["section_index_min_tokens"],
            include_precedent_cards=not memory_covers_adr,
            max_precedent_cards=policy["max_precedent_cards"],
            precedent_cards_max_tokens=policy["precedent_cards_max_tokens"],
            goal=goal,
            definition_of_done=dod,
            memory=memory,
            memory_top_k=memory_policy.top_k if memory_policy is not None else 5,
            memory_max_tokens=memory_policy.max_tokens
            if memory_policy is not None
            else 1000,
        )
    except ContextPackageError as exc:
        if exc.fmea is not None:
            raise CoordinatorError(exc.message, fmea=exc.fmea) from exc
        raise CoordinatorError(exc.message, remedy=exc.remedy) from exc
    package = {
        "context_package_id": f"context-package-{uuid.uuid4()}",
        "batch_id": batch["batch_id"],
        "base_commit": built.base_commit,
        "candidate_commit": built.candidate_commit,
        "diff": built.diff,
        "starting_files": [asdict(item) for item in built.starting_files],
        "symbol_graph": built.symbol_graph,
        "related_tests": built.related_tests,
        "precedent_cards": [asdict(item) for item in built.precedent_cards],
        "file_hashes": built.file_hashes,
        "size_bytes": built.size_bytes,
        "created_at": utils._now(),
        "estimated_tokens": built.estimated_tokens,
        "role": "shared",
        "inclusion_reason": inclusion_reason,
        "schema_version": built.schema_version,
        "goal": built.goal,
        "definition_of_done": built.definition_of_done,
        "memory": built.memory,
        "parser": built.parser,
        "parser_provenance": built.parser_provenance,
        "token_estimator_version": built.token_estimator_version,
        "map_selection": built.map_selection,
        **({"standards": built.standards} if built.standards else {}),
    }
    _reject_sensitive(package, "context package")
    _safe_id(package["context_package_id"], "context package")
    _write_record(ledger, ContextPackageRecord.from_dict(package))
    batch.setdefault("context_packages", []).append(
        {
            "context_package_id": package["context_package_id"],
            "base_commit": package["base_commit"],
            "candidate_commit": package["candidate_commit"],
            "role": "shared",
            "record_sha256": hashlib.sha256(
                _canonical(package).encode("utf-8")
            ).hexdigest(),
        }
    )
    return package


def register_context_package(args: argparse.Namespace) -> JsonObject:
    """Build one Context Package for the current candidate or initial planning snapshot and register it as a
    new immutable, versioned, hashed ledger record -- the same ownership pattern as a risk
    assessment. Read-only over the repository; writes no coordinator or batch state beyond the
    package itself and its pointer entry."""
    repo = _repo(args)
    root = _state_root(args, repo)
    candidate = _candidate_commit(repo, args.candidate_commit)
    requested_role = getattr(args, "role", "shared")
    if requested_role != "shared":
        raise CoordinatorError(
            "Context Packages are batch-shared; role-specific focus stays in the dispatch brief",
            remedy="remove --inclusion-reason role-specific focus; put it in the dispatch brief instead",
        )
    ledger = LifecycleLedger(root)
    with _ledger_lock(ledger):
        batch = _load_batch(root, args.batch)
        _validate_batch_integrity(root, batch)
        if batch.get("state") != "awaiting-approval":
            raise CoordinatorError(
                "a context package requires a batch awaiting coordinator approval",
                remedy="move the batch to awaiting coordinator approval before registering a context package",
            )
        # The base the package is built on (`_persist_context_package`): the pinned integration base,
        # unlike a risk assessment, which measures from the batch's own start (`rebase.batch_base`).
        base = batch.get("integration_base_commit") or batch.get("base_commit")
        if args.base_commit:
            requested_base = _candidate_commit(repo, args.base_commit)
            if requested_base != base:
                raise CoordinatorError(
                    "context package base must match the batch-captured base commit",
                    remedy=f"omit --base-commit, or pass the batch base commit {base}",
                )
        expected = (
            _current_developer_candidate(repo, root, batch) or batch["base_commit"]
        )
        if candidate != expected:
            raise CoordinatorError(
                "candidate commit does not match the current candidate or initial planning snapshot",
                remedy=f"pass the pinned snapshot {expected}",
            )
        package = _persist_context_package(
            repo,
            root,
            ledger,
            batch,
            role="shared",
            snapshot=candidate,
            inclusion_reason=getattr(
                args, "inclusion_reason", "manual immutable context registration"
            ),
            min_starting_files=(
                args.min_starting_files
                if args.min_starting_files is not None
                else _context_package_policy(core_config._config(repo))[
                    "min_starting_files"
                ]
            ),
            max_starting_files=args.max_starting_files,
            max_package_size_bytes=args.max_package_size_bytes,
            max_package_tokens=getattr(args, "max_package_tokens", None),
            symbol_graph_depth=getattr(args, "symbol_graph_depth", None),
            max_related_tests=getattr(args, "max_related_tests", None),
            no_memory=getattr(args, "no_memory", False),
            starting_files=getattr(args, "starting_file", None),
        )
        _safe_id(batch["batch_id"], "batch")
        _replace_record(ledger, BatchRecord.from_dict(batch))
    return package
