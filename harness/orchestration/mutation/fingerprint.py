"""Canonical JSON and the fingerprints of mutants, environments and comparable runs (ADR 0054, §4)."""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING

from .model import AdapterIdentity, MutationComparisonError

if TYPE_CHECKING:
    from .report import MutationReport


def canonical_json(value: object) -> bytes:
    """The canonical UTF-8 JSON bytes every fingerprint hashes."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def sha256_json(value: object) -> str:
    """The sha256 hex digest of `canonical_json(value)`."""
    return hashlib.sha256(canonical_json(value)).hexdigest()


def mutant_fingerprint(
    path: str, symbol: str, category: str, operator_id: str, normalized_diff: str
) -> str:
    """The mutant identity: stable under line shifts, so a waiver survives unrelated edits."""
    return sha256_json([path, symbol, category, operator_id, normalized_diff])


def comparison_fingerprint(
    production: Sequence[tuple[str, str]],
    tool: str,
    tool_version: str,
    operator_ids: Sequence[str],
    categories: Sequence[str],
    selected: Sequence[str],
    environment_fingerprint: str,
) -> str:
    """What two runs must share to be compared; tests are left out so test hardening stays comparable.

    `production` holds `(path, sha256 of content)` pairs of the scope; `selected` holds the mutant
    fingerprints in sampling order.
    """
    return sha256_json(
        {
            "production": sorted([list(pair) for pair in production]),
            "tool": tool,
            "tool_version": tool_version,
            "operator_ids": sorted(operator_ids),
            "categories": list(categories),
            "selected": list(selected),
            "environment_fingerprint": environment_fingerprint,
        }
    )


def default_environment_fingerprint(
    identity: AdapterIdentity, image_digest: str | None
) -> str:
    """The runtime, the platform and the image the mutants ran in."""
    return sha256_json(
        [identity.runtime_name, identity.runtime_version, sys.platform, image_digest]
    )


def ensure_comparable(before: MutationReport, after: MutationReport) -> None:
    """Refuse to compare two reports whose `comparison_fingerprint` values differ."""
    if before.comparison_fingerprint != after.comparison_fingerprint:
        raise MutationComparisonError(
            "mutation reports are not comparable: comparison_fingerprint "
            f"{before.comparison_fingerprint} != {after.comparison_fingerprint}",
            remedy="compare runs over the same production code, tool, operators, sample "
            "and environment",
        )


def score_delta(before: MutationReport, after: MutationReport) -> float | None:
    """`after.score - before.score` for comparable reports; `None` when either has no score."""
    ensure_comparable(before, after)
    if before.score is None or after.score is None:
        return None
    return after.score - before.score
