"""The «Доступы» tab of one dispatch: its launch facts and environment checks, as the TUI shows
them (#1388).

Only allowlisted fields reach a client: identifiers and names clipped to `ID_BYTES`, the worktree
as its directory name and never a path, and the error of a runtime failure redacted and clipped
to `MESSAGE_BYTES`. Pure: the caller reads the dispatch and status records.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePath

from ....orchestration.worker_observation import redact_visible
from ...kernel.json_fields import text
from ...kernel.protocol import ID_BYTES, MESSAGE_BYTES, _clip

# The environment checks of the TUI, in its order; a check the ledger does not record is skipped.
READINESS_CHECKS = ("Checkout", "Git metadata", "Ledger / inbox", "Self-report")
# A snapshot commit is shown by its first twelve hex digits, as the TUI does.
COMMIT_CHARS = 12


@dataclass(frozen=True)
class ReadinessCheck:
    """One environment check: `ok` confirmed, `fail` refuted, `skipped` not checked."""

    name: str
    state: str


@dataclass(frozen=True)
class WorkerContext:
    """The launch facts of a dispatch; "" for a fact the ledger does not record."""

    dispatch_id: str
    role: str
    runtime: str
    model: str
    effort: str
    access_mode: str
    runtime_session_id: str
    snapshot_commit: str
    worktree: str
    failure_kind: str
    failure_error: str
    readiness: tuple[ReadinessCheck, ...]

    def to_wire(self) -> dict[str, object]:
        return {
            "dispatch_id": self.dispatch_id,
            "role": self.role,
            "runtime": self.runtime,
            "model": self.model,
            "effort": self.effort,
            "access_mode": self.access_mode,
            "runtime_session_id": self.runtime_session_id,
            "snapshot_commit": self.snapshot_commit,
            "worktree": self.worktree,
            "failure_kind": self.failure_kind,
            "failure_error": self.failure_error,
            "readiness": [
                {"name": check.name, "state": check.state} for check in self.readiness
            ],
        }


def _mapping(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _id(value: object) -> str:
    return _clip(text(value), ID_BYTES)


def _check(value: object) -> str:
    return "ok" if value is True else "fail" if value is False else "skipped"


def worker_context(
    dispatch: Mapping[str, object], status: Mapping[str, object] | None
) -> WorkerContext:
    """The context of a dispatch from its record and status record."""
    found = status or {}
    dispatch_id = text(dispatch.get("dispatch_id"))
    receipt = _mapping(found.get("adapter_receipt"))
    session = (
        receipt.get("runtime_session_id")
        if receipt.get("dispatch_id") == dispatch_id
        else None
    )
    failure = _mapping(found.get("runtime_failure"))
    worktree = text(dispatch.get("worktree"))
    checks = {
        "Checkout": _mapping(found.get("worktree_attestation")).get("match"),
        "Self-report": _mapping(found.get("model_self_report")).get("match"),
    }
    return WorkerContext(
        dispatch_id=_id(dispatch_id),
        role=_id(dispatch.get("role")),
        runtime=_id(dispatch.get("resolved_runtime")),
        model=_id(dispatch.get("resolved_model")),
        effort=_id(dispatch.get("resolved_effort")),
        access_mode=_id(_mapping(dispatch.get("runtime_access")).get("mode"))
        or "inherit",
        runtime_session_id=_id(session),
        snapshot_commit=text(dispatch.get("snapshot_commit"))[:COMMIT_CHARS],
        worktree=_id(PurePath(worktree).name if worktree else ""),
        failure_kind=_id(failure.get("kind")),
        failure_error=_clip(redact_visible(text(failure.get("error"))), MESSAGE_BYTES)
        if failure
        else "",
        readiness=tuple(
            ReadinessCheck(name, _check(checks.get(name))) for name in READINESS_CHECKS
        ),
    )
