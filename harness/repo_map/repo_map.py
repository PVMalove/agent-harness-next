#!/usr/bin/env python3
"""Детерминированная offline-карта репозитория (Repo Map) для закреплённого коммита Git."""

from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Literal


def _bootstrap_standalone_package() -> None:
    """Alias ``harness`` only when executed as a standalone installed script (`.harness/repo_map/repo_map.py`)."""
    harness_root: Path = Path(__file__).resolve().parents[1]
    repo_root: Path = harness_root.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    if harness_root.name != "harness" or not (harness_root / "__init__.py").is_file():
        spec = importlib.machinery.ModuleSpec("harness", None, is_package=True)
        spec.submodule_search_locations = [str(harness_root)]
        sys.modules["harness"] = importlib.util.module_from_spec(spec)


if __name__ == "__main__":
    _bootstrap_standalone_package()

from harness.errors import HarnessError, PolicyError, print_and_exit
from harness.fmea import triggers
from harness.fmea.ids import FmeaId
from harness.repo_map.backend import BundleParserBackend, ParserBackend
from harness.repo_map.budget import select_within_budget, sized
from harness.repo_map.cache import (
    GENERAL_CACHE,
    RESULTS_CACHE,
    cache_key,
    read_cache,
    write_cache,
)
from harness.repo_map.git_source import RepoMapGitError, resolve_commit, tracked_paths
from harness.repo_map.graph import Diagnostic, EdgeRecord, build_graph, rank_paths
from harness.repo_map.policy import (
    DEFAULT_MAX_TOKENS,
    RepoMapPolicy,
    load_policy,
    path_allowed,
)
from harness.storage import storage_path
from harness.token_estimator import TOKEN_ESTIMATOR_VERSION

__all__ = [
    "BundleParserBackend",
    "ParserBackend",
    "RepoMapGitError",
    "RepoMapPolicy",
    "build_map",
    "load_policy",
    "main",
]

MINIMAL_POLICY_REASON = "policy requested minimal tier"


def _policy_provenance(policy: RepoMapPolicy, max_tokens: int) -> dict[str, object]:
    """Поля `parser_provenance`, описывающие политику и лимиты запуска."""
    return {
        "policy_mode": "enforced" if policy.enforced else "portable",
        "policy_sha256": policy.sha256,
        "policy_tier": policy.tier,
        "max_file_bytes": policy.max_file_bytes,
        "max_files": policy.max_files,
        "max_path_length": policy.max_path_length,
        "max_symbol_length": policy.max_symbol_length,
        "max_signature_length": policy.max_signature_length,
        "timeout_seconds": policy.timeout_seconds,
        "max_tokens": max_tokens,
    }


def _build_map(
    pinned: str,
    paths: list[str],
    max_tokens: int,
    seed_sets: Sequence[list[str]],
    policy: RepoMapPolicy,
    backend: ParserBackend | None,
    *,
    degradation_reason: str = MINIMAL_POLICY_REASON,
) -> list[str]:
    """Построить карты для уже отобранных путей: один разбор и граф, затем ранжирование и отбор
    файлов в бюджет для каждого набора seeds из `seed_sets`, в том же порядке.

    Без backend (уровень `minimal`) карта содержит только пути. Если backend деградировал, карта тоже
    `minimal`, а причина попадает в `degradation_reason`. Задача и общая карта (без seeds) одного
    коммита поэтому стоят один разбор.
    """
    files: dict[str, dict[str, object]] = {path: {"path": path} for path in paths}
    edges: list[EdgeRecord] = []
    diagnostics: list[Diagnostic] = []
    tier: Literal["minimal", "full"] = "minimal"
    parser: Literal["path-only", "bundle"] = "path-only"
    bundle_provenance: dict[str, object] = {}
    if backend is not None:
        parsed = backend.parse(pinned, paths)
        degradation_reason = parsed.reason
        bundle_provenance = parsed.provenance
        if parsed.applied:
            tier, parser = "full", "bundle"
            files = parsed.records
            diagnostics = parsed.diagnostics
            edges = build_graph(
                files,
                parsed.facts,
                diagnostics,
                policy,
                parsed.extension_grammars,
                manifests=parsed.manifests,
            )
    payload: dict[str, object] = {
        "schema_version": 1,
        "commit": pinned,
        "tier": tier,
        "parser": parser,
        "degradation_reason": degradation_reason,
        "token_estimator_version": TOKEN_ESTIMATOR_VERSION,
        "parser_provenance": {
            **_policy_provenance(policy, max_tokens),
            **bundle_provenance,
        },
        "files": [],
        "edges": [],
        "diagnostics": [],
        "estimated_tokens": 0,
    }
    if sized(payload)[1] > max_tokens:
        raise PolicyError(
            f"--max-tokens={max_tokens} is too small for Repo Map metadata",
            fmea=FmeaId.REPO_MAP_BUDGET_EXCEEDED,
        )
    rankings = [
        rank_paths(list(files), edges, sorted(set(seeds) & files.keys()))
        for seeds in seed_sets
    ]
    return [
        select_within_budget(
            dict(payload),
            ranking.ordered,
            files,
            edges,
            diagnostics,
            max_tokens,
            unreachable=ranking.unreachable,
        )
        for ranking in rankings
    ]


def _check_budget(max_tokens: int, policy: RepoMapPolicy) -> None:
    """Проверить бюджет запроса против политики."""
    if max_tokens < 1:
        raise PolicyError(
            "--max-tokens must be positive",
            remedy="pass a positive integer to --max-tokens",
        )
    if policy.max_tokens is not None and max_tokens > policy.max_tokens:
        raise PolicyError(
            f"--max-tokens={max_tokens} exceeds repo_map_policy.max_tokens={policy.max_tokens}",
            fmea=FmeaId.REPO_MAP_BUDGET_EXCEEDED,
        )


def _allowed_paths(repo: Path, pinned: str, policy: RepoMapPolicy) -> list[str]:
    """Tracked-пути коммита, разрешённые политикой, с проверкой лимита `max_files`."""
    paths = [
        path
        for path in tracked_paths(repo, pinned, policy.timeout_seconds)
        if path_allowed(path, policy)
    ]
    if len(paths) > policy.max_files:
        raise PolicyError(
            f"Repo Map has {len(paths)} policy-approved files, above repo_map_policy.max_files={policy.max_files}",
            fmea=FmeaId.REPO_MAP_BUDGET_EXCEEDED,
        )
    return paths


def build_map(
    repo: Path,
    commit: str,
    max_tokens: int,
    seeds: list[str],
    policy: RepoMapPolicy | None = None,
    *,
    cache_dir: Path | None = None,
    backend: ParserBackend | None = None,
    read_only: bool = False,
    bypass_cache: bool = False,
) -> str:
    """Построить Repo Map для коммита, по возможности переиспользуя проверенную запись кэша.

    Проверяет бюджет и политику, закрепляет коммит и отбирает tracked-пути. Для уровня `full` парсер
    берётся из `backend`, по умолчанию — `BundleParserBackend`. Результат кэшируется, если запрос
    `full` не деградировал. При `bypass_cache=True` существующая запись кэша игнорируется и
    перезаписывается свежим результатом (несовместимо с `read_only=True`).
    """
    if read_only and bypass_cache:
        raise PolicyError(
            "--no-cache cannot be combined with read-only mode",
            remedy="drop --no-cache or run without read-only mode",
        )
    effective_policy = policy or RepoMapPolicy()
    _check_budget(max_tokens, effective_policy)
    pinned = resolve_commit(repo, commit, effective_policy.timeout_seconds)
    paths = _allowed_paths(repo, pinned, effective_policy)
    normalized_seeds = sorted(set(seeds) & set(paths))
    if effective_policy.tier == "full" and backend is None:
        backend = BundleParserBackend(repo, effective_policy)
    elif effective_policy.tier == "minimal":
        backend = None
    identity = backend.identity() if backend is not None else None
    # Without an explicit `cache_dir`, the general map (no seeds) and task maps live in separate
    # directories: the console serves only the general one, never another task's map.
    general_root = (
        cache_dir if cache_dir is not None else storage_path(repo, *GENERAL_CACHE)
    )
    root = (
        general_root
        if cache_dir is not None or not normalized_seeds
        else storage_path(repo, *RESULTS_CACHE)
    )
    key = cache_key(pinned, normalized_seeds, max_tokens, effective_policy, identity)
    cached = None if bypass_cache else read_cache(root, key, pinned)
    if cached is not None and (
        backend is None or json.loads(cached).get("tier") == "full"
    ):
        return cached
    if read_only:
        return _build_map(
            pinned,
            paths,
            max_tokens,
            [normalized_seeds],
            effective_policy,
            None,
            degradation_reason=(
                "read-only request has no matching cached parser result"
                if backend is not None
                else MINIMAL_POLICY_REASON
            ),
        )[0]
    seed_sets = [normalized_seeds]
    general_key = cache_key(pinned, [], max_tokens, effective_policy, identity)
    # A task build parses the whole commit anyway; ranking it once more without seeds caches the
    # general map of the commit for the console at the cost of one more budget selection.
    if root != general_root and (
        bypass_cache or read_cache(general_root, general_key, pinned) is None
    ):
        seed_sets.append([])
    results = _build_map(
        pinned, paths, max_tokens, seed_sets, effective_policy, backend
    )
    if backend is None or json.loads(results[0])["tier"] == "full":
        write_cache(root, key, results[0])
        if len(results) > 1:
            write_cache(general_root, general_key, results[1])
    return results[0]


def main() -> int:
    """Точка входа CLI: разобрать аргументы, загрузить политику и напечатать карту; вернуть код выхода."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--commit", required=True)
    parser.add_argument("--seed", action="append", default=[])
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="ignore any existing cached Repo Map entry and overwrite it with a fresh build",
    )
    args = parser.parse_args()
    # The context builder reads the map as UTF-8; a legacy Windows code page cannot encode a
    # non-ASCII path.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        policy_path = args.policy or args.repo / ".harness" / "orchestration.json"
        policy = load_policy(policy_path, explicit=args.policy is not None)
        if args.max_tokens is not None:
            max_tokens = args.max_tokens
        elif policy.max_tokens is not None:
            max_tokens = policy.max_tokens
        else:
            max_tokens = DEFAULT_MAX_TOKENS
        sys.stdout.write(
            build_map(
                args.repo,
                args.commit,
                max_tokens,
                args.seed,
                policy,
                cache_dir=args.cache_dir,
                bypass_cache=args.no_cache,
            )
        )
    except HarnessError as exc:
        triggers.record_error(args.repo, exc, source="repo-map", command="repo-map")
        return print_and_exit(exc)
    except ValueError as exc:
        return print_and_exit(
            PolicyError(
                str(exc),
                remedy="inspect the Repo Map input and project policy, then retry",
            )
        )
    triggers.record_success(args.repo, source="repo-map", command="repo-map")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
