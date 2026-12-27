"""The effective write scope of a batch: its immutable plan scope plus its scope extensions.

A batch keeps ``allowed_paths`` equal to its immutable plan. An approved scope extension (issue
#1330, ADR 0045) is appended to the batch's ``scope_extensions`` list and never rewritten; the
scope the next dispatch gets is the plan scope plus every extension in order. A dispatch created
before an extension keeps the scope it was created with, so its record matches one of the
historical scopes, never only the current one.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

from harness.orchestration.core.logging_context import log_guard_event
from harness.orchestration.core.utils import CoordinatorError, JsonObject, _non_empty

_logger = logging.getLogger(__name__)
_SOURCE_CONTEXT = "harness.orchestration.core.scope"

EXTENSION_FIELDS = frozenset(
    {
        "paths",
        "reason",
        "approved_by",
        "approved_at",
        "approver",
        "dispatch_id",
        "extended_at",
    }
)


def scope_extensions(batch: Mapping[str, object]) -> list[JsonObject]:
    """The batch's appended scope extensions, oldest first; a malformed list is refused."""
    value = batch.get("scope_extensions", [])
    if not isinstance(value, list):
        log_guard_event(
            _logger,
            "scope.extension_invalid",
            "batch scope_extensions is not a list",
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            batch_id=str(batch["batch_id"]) if batch.get("batch_id") else None,
        )
        raise CoordinatorError(
            "batch scope_extensions is not a list",
            remedy="the batch scope_extensions record is malformed -- restore the batch record "
            "from the ledger history",
        )
    for entry in value:
        validate_extension(entry)
    return value


def validate_extension(entry: object) -> None:
    """One appended extension: its paths, reason, approval and the report that asked for it."""
    if (
        not isinstance(entry, dict)
        or set(entry) != EXTENSION_FIELDS
        or not isinstance(entry["paths"], list)
        or not entry["paths"]
        or not all(_non_empty(path) for path in entry["paths"])
        or not all(
            _non_empty(entry[key])
            for key in ("reason", "approved_by", "approved_at", "extended_at")
        )
        or entry["approver"] not in ("human", "policy")
        or not (entry["dispatch_id"] is None or _non_empty(entry["dispatch_id"]))
    ):
        log_guard_event(
            _logger,
            "scope.extension_invalid",
            "batch scope_extensions holds a malformed entry",
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
        )
        raise CoordinatorError(
            "batch scope_extensions holds a malformed entry",
            remedy="the batch scope_extensions record is malformed -- restore the batch record "
            "from the ledger history",
        )


def _extend(base: list[str], extensions: list[JsonObject]) -> list[str]:
    paths = list(base)
    for entry in extensions:
        paths.extend(path for path in entry["paths"] if path not in paths)
    return paths


def effective_allowed_paths(batch: Mapping[str, object]) -> list[str] | None:
    """The scope the next dispatch of ``batch`` gets; ``None`` for a batch planned before
    explicit scopes, which has no extensions either."""
    base = batch.get("allowed_paths")
    if not isinstance(base, list):
        return None
    return _extend(base, scope_extensions(batch))


def historical_scopes(batch: Mapping[str, object]) -> list[list[str] | None]:
    """Every scope a dispatch of ``batch`` may have been created with: the plan scope, then the
    plan scope plus the first one, two, ... extensions."""
    base = batch.get("allowed_paths")
    if not isinstance(base, list):
        return [None]
    extensions = scope_extensions(batch)
    return [_extend(base, extensions[:count]) for count in range(len(extensions) + 1)]
